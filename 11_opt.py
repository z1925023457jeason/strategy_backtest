# -*- coding: utf-8 -*-
"""阶段11：改进版策略（显式复合评分 + 扣非PEG + 股息率 + 季度调仓/缓冲 + 行业上限）"""
import json, os, math, statistics
from collections import defaultdict, Counter
import importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("bt", os.path.join(HERE, "06_backtest.py"))
bt = importlib.util.module_from_spec(spec); spec.loader.exec_module(bt)

FIN_BY_CODE = bt.FIN_BY_CODE
INCOME = bt.INCOME
POOL = bt.POOL
K = bt.K
CAL = bt.CAL
PREV = bt.PREV

# ---------- 分红与年报EPS ----------
DIV = defaultdict(dict)
for _y in range(2018, 2026):
    _p = os.path.join(bt.DATA, "div", "%d.json" % _y)
    for r in json.load(open(_p, encoding="utf-8")):
        if r.get("ASSIGN_PROGRESS") != "实施分配":
            continue
        b = r.get("PRETAX_BONUS_RMB")
        if b is None:
            continue
        c = r["SECURITY_CODE"]
        DIV[c][_y] = DIV[c].get(_y, 0.0) + float(b) / 10.0

EPS_FY = defaultdict(dict)
for code, fbc in FIN_BY_CODE.items():
    for rd, r in fbc.items():
        if rd.endswith("12-31") and r.get("BASIC_EPS") is not None:
            EPS_FY[code][int(rd[:4])] = float(r["BASIC_EPS"])

# ---------- 利润表 TTM ----------
def inc_val(rd, code, i):
    v = INCOME.get(rd, {}).get(code)
    if not v:
        return None
    return v[i]

def ttm(code, rd, i):
    if rd.endswith("12-31"):
        return inc_val(rd, code, i)
    y = int(rd[:4]); md = rd[5:]
    a = inc_val(rd, code, i)
    b = inc_val("%d-12-31" % (y - 1), code, i)
    c = inc_val("%d-%s" % (y - 1, md), code, i)
    if a is None or b is None or c is None:
        return None
    return a + b - c

# ---------- 指标 ----------
def metrics(code, rd, price, win, cfg):
    fbc = FIN_BY_CODE.get(code)
    if not fbc:
        return None
    row = fbc.get(rd)
    if not row:
        return None
    eps = row.get("BASIC_EPS"); ded = row.get("DEDUCT_BASIC_EPS")
    roe = row.get("WEIGHTAVG_ROE"); ystz = row.get("YSTZ"); sjltz = row.get("SJLTZ")
    if eps is None or roe is None or ystz is None or sjltz is None or eps <= 0:
        return None
    if rd.endswith("12-31"):
        ttm_eps = eps
    else:
        y = int(rd[:4]); mmdd = rd[4:]
        a = fbc.get("%d-12-31" % (y - 1), {}).get("BASIC_EPS")
        b = fbc.get("%d%s" % (y - 1, mmdd), {}).get("BASIC_EPS")
        if a is None or b is None:
            return None
        ttm_eps = eps + a - b
    if ttm_eps <= 0:
        return None
    pe = price / ttm_eps
    pe_max = cfg.get("pe_max", 25)
    if not (0 < pe < pe_max):
        return None
    # 扣非占比（当期权责发生制口径，单期）
    ratio = None
    if ded is not None:
        ratio = ded / eps
    else:
        iv = INCOME.get(rd, {}).get(code)
        if iv and iv[0] and iv[0] > 0 and iv[1] is not None:
            ratio = iv[1] / iv[0]
    if ratio is None:
        return None
    ded_roe = roe * ratio
    if ded_roe <= cfg.get("roe_min", 3):
        return None
    if ystz <= cfg.get("ystz_min", 5):
        return None
    if sjltz <= 0:
        return None
    # 扣非净利 TTM 同比
    np0 = ttm(code, rd, 0); dn0 = ttm(code, rd, 1)
    y1 = "%d-%s" % (int(rd[:4]) - 1, rd[5:])
    np1 = ttm(code, y1, 0); dn1 = ttm(code, y1, 1)
    if None in (np0, dn0, np1, dn1) or np0 <= 0 or dn0 <= 0 or dn1 <= 0:
        return None
    ded_share = dn0 / np0
    if ded_share < cfg.get("ded_share_min", 0.8):
        return None
    g = dn0 / dn1 - 1.0
    if g <= 0:
        return None
    gcap = cfg.get("g_cap", 100.0)   # 增速上限（%），防低基数
    g_eff = min(g * 100.0, gcap)
    peg = pe / g_eff
    if not (cfg.get("peg_min", 0.3) <= peg <= cfg.get("peg_max", 1.5)):
        return None
    # 股息率 & 支付率（近3个财年）
    cs = DIV.get(code, {})
    div_sum = sum(cs.get(yy, 0.0) for yy in win)
    eps_sum = sum(EPS_FY.get(code, {}).get(yy, 0.0) for yy in win)
    if eps_sum <= 0:
        return None
    payout = div_sum / eps_sum
    if not (cfg.get("payout_min", 0.3) <= payout <= cfg.get("payout_max", 1.0)):
        return None
    dy = (div_sum / 3.0) / price * 100.0
    if dy < cfg.get("dy_min", 3.0):
        return None
    ind = row.get("PUBLISHNAME") or "?"
    return {"pe": round(pe, 2), "roe": round(ded_roe, 2), "ystz": round(ystz, 2),
            "g": round(g * 100, 2), "peg": round(peg, 3), "dy": round(dy, 2),
            "payout": round(payout, 3), "deds": round(ded_share, 3), "ind": ind}

def _pct(vals, higher_better):
    n = len(vals)
    order = sorted(range(n), key=lambda i: vals[i], reverse=higher_better)
    p = [0.0] * n
    for pos, i in enumerate(order):
        p[i] = 1.0 - pos / (n - 1) if n > 1 else 1.0
    return p

def rank_codes(cands, cfg):
    w = cfg.get("weights", {"peg": 0.4, "dy": 0.3, "roe": 0.3})
    n = len(cands)
    score = [0.0] * n
    for k, wk in w.items():
        vals = [c[1][k] for c in cands]
        higher = k in ("dy", "roe")
        p = _pct(vals, higher)
        for i in range(n):
            score[i] += wk * p[i]
    idx = sorted(range(n), key=lambda i: -score[i])
    out = []
    for i in idx:
        c, m = cands[i]
        d = dict(m); d["score"] = round(score[i], 4)
        out.append((c, d))
    return out

def rebal_dates(freq):
    rs = bt.REBAL
    if freq == "M":
        return list(rs)
    if freq == "Q":
        return [d for d in rs if d == "2021-10-15" or d[5:7] in ("01", "04", "07", "10")]
    if freq == "SA":   # 半年
        return [d for d in rs if d == "2021-10-15" or d[5:7] in ("01", "07")]
    return list(rs)

# ---------- 回测引擎（改进版） ----------
def run(cfg=None):
    cfg = cfg or {}
    N = cfg.get("N", 20)
    buffer = cfg.get("buffer", int(N * 1.5))
    fee_b = cfg.get("fee_buy", 0.0010)
    fee_s = cfg.get("fee_sell", 0.0015)
    ind_cap = cfg.get("ind_cap", 0.30)
    max_single = cfg.get("max_single", 0.10)
    rebal = set(rebal_dates(cfg.get("freq", "Q")))
    days = [d for d in CAL if "2021-10-15" <= d <= "2026-12-25"]
    cash = float(cfg.get("capital", 1_000_000.0))
    pos = {}
    last_close = {}
    pending = set()
    nav_rows, trades, lists = [], [], {}
    stop_lu = cfg.get("block_limitup_buy", True)
    block_ld = cfg.get("block_limitdown_sell", True)

    def rec_d(code, d):
        return K.get(code, {}).get(d)

    def open_px(code, d):
        r = rec_d(code, d)
        return r[0] if (r and r[4] > 0) else None

    OPCT = {}
    for code, k in K.items():
        ds = sorted(k.keys())
        p = {}
        for j in range(1, len(ds)):
            if k[ds[j - 1]][1] > 0:
                p[ds[j]] = k[ds[j]][0] / k[ds[j - 1]][1] - 1.0
        OPCT[code] = p

    def can_sell(code, d):
        r = rec_d(code, d)
        if not r or r[4] <= 0:
            return False
        if block_ld:
            p = OPCT.get(code, {}).get(d)
            if p is not None and p <= -(bt.thr(code) - 0.003):
                return False
        return True

    def can_buy(code, d):
        r = rec_d(code, d)
        if not r or r[4] <= 0:
            return False
        if stop_lu:
            p = OPCT.get(code, {}).get(d)
            if p is not None and p >= bt.thr(code) - 0.003:
                return False
        return True

    def sell(code, d, price, reason):
        nonlocal cash
        if code not in pos:
            return
        sh = pos.pop(code)
        amt = sh * price
        cash += amt * (1 - fee_s)
        trades.append({"date": d, "code": code, "side": "S", "price": round(price, 3),
                       "shares": sh, "amount": round(amt, 2), "reason": reason})

    def buy(code, d, price, amt, reason):
        nonlocal cash
        if price <= 0 or amt <= 0:
            return
        sh = int(amt / price / 100) * 100
        if sh <= 0:
            return
        cost = sh * price
        if cost * (1 + fee_b) > cash:
            sh = int(cash / (price * (1 + fee_b)) / 100) * 100
            if sh <= 0:
                return
            cost = sh * price
        cash -= cost * (1 + fee_b)
        pos[code] = pos.get(code, 0) + sh
        trades.append({"date": d, "code": code, "side": "B", "price": round(price, 3),
                       "shares": sh, "amount": round(cost, 2), "reason": reason})

    def build(t, held):
        rd = POOL[t]["rd"]; prev = PREV[t]; win = POOL[t]["win"]
        cands = []
        for c in POOL[t]["codes"]:
            rec = K.get(c, {}).get(prev)
            if not rec or rec[4] <= 0:
                continue
            m = metrics(c, rd, rec[1], win, cfg)
            if m:
                cands.append((c, m))
        if not cands:
            return [], {}, []
        order = rank_codes(cands, cfg)
        rank = {c: i for i, (c, _) in enumerate(order)}
        max_per = int(ind_cap * N) if ind_cap else 0
        chosen, ind_count = [], Counter()
        for c, m in order:
            if c in held and rank[c] < buffer:
                chosen.append(c); ind_count[m["ind"]] += 1
        for c, m in order:
            if len(chosen) >= N:
                break
            if c in chosen or c in held:
                continue
            if max_per and ind_count[m["ind"]] >= max_per:
                continue
            chosen.append(c); ind_count[m["ind"]] += 1
        return chosen, rank, order

    for i, d in enumerate(days):
        for code in list(pos.keys()):
            r = rec_d(code, d)
            if r and r[4] > 0:
                last_close[code] = r[1]
        # A. 待卖（停牌/跌停顺延）
        for code in list(pending):
            if code not in pos:
                pending.discard(code); continue
            if can_sell(code, d):
                sell(code, d, open_px(code, d), "pending_sell")
                pending.discard(code)
        sold_today = set()
        # C. 调仓
        if d in rebal:
            held = set(pos.keys())
            chosen, rank, order = build(d, held)
            lists[d] = {"picks": [dict(code=c, **m) for c, m in order],
                        "chosen": chosen, "n_qual": len(order)}
            for code in list(pos.keys()):
                if code in chosen:
                    continue
                if can_sell(code, d):
                    sell(code, d, open_px(code, d), "rebalance_out")
                else:
                    pending.add(code)
            sold_today = set(t["code"] for t in trades if t["date"] == d and t["side"] == "S")
            if chosen:
                total = cash
                for code, sh in pos.items():
                    px = open_px(code, d) or last_close.get(code, 0.0)
                    total += sh * px
                pend_val = 0.0
                for code in pending:
                    if code in pos:
                        px = open_px(code, d) or last_close.get(code, 0.0)
                        pend_val += pos[code] * px
                investable = max(total - pend_val, 0.0)
                target = investable / len(chosen)
                if max_single:
                    target = min(target, total * max_single)
                buys = []
                for code in chosen:
                    if code in sold_today:
                        continue
                    px = open_px(code, d)
                    if px is None:
                        continue
                    cur = pos.get(code, 0) * px
                    if cur < target * 0.995:
                        buys.append((code, px, target - cur))
                    elif cur > target * 1.005:
                        if code in pending or not can_sell(code, d):
                            continue
                        excess = cur - target
                        sh = int(excess / px / 100) * 100
                        if sh > 0 and sh <= pos.get(code, 0):
                            amt = sh * px
                            pos[code] -= sh
                            if pos[code] <= 0:
                                pos.pop(code)
                            cash += amt * (1 - fee_s)
                            trades.append({"date": d, "code": code, "side": "S", "price": round(px, 3),
                                           "shares": sh, "amount": round(amt, 2), "reason": "rebalance_trim"})
                total_need = sum(b[2] for b in buys)
                scale = 1.0
                if total_need > 0 and total_need > cash:
                    scale = cash / total_need * 0.999
                for code, px, need in buys:
                    if not can_buy(code, d):
                        continue
                    buy(code, d, px, need * scale, "rebalance_in")
        for code in pos.keys():
            r = rec_d(code, d)
            if r and r[4] > 0:
                last_close[code] = r[1]
        val = cash
        for code, sh in pos.items():
            val += sh * last_close.get(code, 0.0)
        nav_rows.append((d, val, cash, len(pos)))

    return {"nav": nav_rows, "trades": trades, "lists": lists}

def summarize(tag, cfg):
    res = run(cfg)
    p = bt.perf(res["nav"])
    trades = res["trades"]
    buy_amt = sum(t["amount"] for t in trades if t["side"] == "B")
    sell_amt = sum(t["amount"] for t in trades if t["side"] == "S")
    avg_nav = sum(x[1] for x in res["nav"]) / len(res["nav"])
    years = len(res["nav"]) / 243.0
    turn = (buy_amt + sell_amt) / 2 / avg_nav / years
    nq = [v["n_qual"] for v in res["lists"].values()]
    out = {"tag": tag, "ann": round(p["ann"], 4), "total": round(p["total"], 4),
           "mdd": round(p["mdd"], 4), "vol": round(p["vol"], 4), "sharpe": round(p["sharpe"], 3),
           "calmar": round(p["calmar"], 3), "month_win": round(p["month_win"], 3),
           "turnover_1way": round(turn, 2), "n_trades": len(trades),
           "yearly": {k: round(v, 4) for k, v in p["yearly"].items()},
           "avg_pos": round(sum(x[3] for x in res["nav"]) / len(res["nav"]), 2),
           "qual_min": min(nq), "qual_med": int(statistics.median(nq)), "qual_max": max(nq)}
    return out, res

BASE = {"N": 20, "buffer": 30, "freq": "Q", "weights": {"peg": 0.4, "dy": 0.3, "roe": 0.3},
        "pe_max": 25, "roe_min": 3, "ystz_min": 5, "ded_share_min": 0.8,
        "peg_min": 0.3, "peg_max": 1.5, "g_cap": 100, "payout_min": 0.3, "payout_max": 1.0,
        "dy_min": 3.0, "ind_cap": 0.30, "max_single": 0.10, "block_limitup_buy": True,
        "block_limitdown_sell": True}

if __name__ == "__main__":
    import sys
    mode = sys.argv[1] if len(sys.argv) > 1 else "diag"
    if mode == "diag":
        for t in rebal_dates("Q"):
            rd = POOL[t]["rd"]; prev = PREV[t]; win = POOL[t]["win"]
            tot = len(POOL[t]["codes"]); n_pass = 0; n_noinc = 0; n_dy = 0; metrics_list = []
            for c in POOL[t]["codes"]:
                rec = K.get(c, {}).get(prev)
                if not rec or rec[4] <= 0:
                    continue
                m = metrics(c, rd, rec[1], win, BASE)
                if m:
                    n_pass += 1; metrics_list.append(m)
            print(t, rd, "pool", tot, "pass", n_pass,
                  ("medPE %.1f medDy %.2f medPEG %.2f medROE %.1f" % (
                      statistics.median(x["pe"] for x in metrics_list),
                      statistics.median(x["dy"] for x in metrics_list),
                      statistics.median(x["peg"] for x in metrics_list),
                      statistics.median(x["roe"] for x in metrics_list))) if metrics_list else "")
    else:
        out, res = summarize("improved_base", BASE)
        print(json.dumps(out, ensure_ascii=False, indent=1))
