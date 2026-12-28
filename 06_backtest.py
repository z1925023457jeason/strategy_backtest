# -*- coding: utf-8 -*-
"""阶段6：策略回测引擎（主策略 + 变体）"""
import json, os, math, csv, sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
RES = os.path.join(HERE, "results")
os.makedirs(RES, exist_ok=True)

def load(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)

# ---------- 数据加载 ----------
FIN = {}
for fn in os.listdir(os.path.join(DATA, "fin")):
    rd = fn[:-5]
    FIN[rd] = {r["SECURITY_CODE"]: r for r in load(os.path.join(DATA, "fin", fn))}
FIN_BY_CODE = defaultdict(dict)
for rd, m in FIN.items():
    for c, r in m.items():
        FIN_BY_CODE[c][rd] = r

POOL = load(os.path.join(DATA, "pool.json"))
# 利润表扣非补丁（Q1/Q3 业绩报表缺 DEDUCT_BASIC_EPS）
INCOME = {}
_inc_dir = os.path.join(DATA, "income")
if os.path.isdir(_inc_dir):
    for fn in os.listdir(_inc_dir):
        INCOME[fn[:-5]] = load(os.path.join(_inc_dir, fn))
REBAL = load(os.path.join(DATA, "rebal.json"))
IDX = load(os.path.join(DATA, "index.json"))
CAL = sorted(IDX["hs300"].keys())
CAL_IDX = {d: i for i, d in enumerate(CAL)}
PREV = {d: CAL[i - 1] if i > 0 else None for i, d in enumerate(CAL)}
NEXT = {d: CAL[i + 1] if i + 1 < len(CAL) else None for i, d in enumerate(CAL)}

POOL_CODES = set()
for v in POOL.values():
    POOL_CODES.update(v["codes"])
# 额外：所有出现在回测期的候选池的代码（含变体可能需要）
K = {}
for c in POOL_CODES:
    p = os.path.join(DATA, "kline", c + ".json")
    if os.path.exists(p):
        K[c] = load(p)

def thr(code):
    return 0.198 if code[:3] in ("300", "301") else 0.098

# 预计算涨跌幅（按有交易日的相邻记录）
PCT = {}
for code, k in K.items():
    ds = sorted(k.keys())
    p = {}
    for j in range(1, len(ds)):
        a = k[ds[j - 1]][1]
        if a > 0:
            p[ds[j]] = k[ds[j]][1] / a - 1.0
    PCT[code] = p

# ---------- 选股 ----------
def metrics(code, rd, price):
    fbc = FIN_BY_CODE.get(code)
    if not fbc:
        return None
    row = fbc.get(rd)
    if not row:
        return None
    eps = row.get("BASIC_EPS"); ded = row.get("DEDUCT_BASIC_EPS")
    roe = row.get("WEIGHTAVG_ROE"); ystz = row.get("YSTZ"); sjltz = row.get("SJLTZ")
    if eps is None or roe is None or ystz is None or sjltz is None:
        return None
    if eps <= 0:
        return None
    # 扣非/归母比例：优先用业绩报表 EPS 比，缺失时用利润表补丁
    ratio = None
    if ded is not None:
        ratio = ded / eps
    else:
        inc = INCOME.get(rd, {}).get(code)
        if inc and inc[0] and inc[0] > 0 and inc[1] is not None:
            ratio = inc[1] / inc[0]
    if ratio is None:
        return None
    if rd.endswith("12-31"):
        ttm = eps
    else:
        y = int(rd[:4]); mmdd = rd[4:]
        a = fbc.get("%d-12-31" % (y - 1), {}).get("BASIC_EPS")
        b = fbc.get("%d%s" % (y - 1, mmdd), {}).get("BASIC_EPS")
        if a is None or b is None:
            return None
        ttm = eps + a - b
    if ttm <= 0:
        return None
    pe = price / ttm
    if not (0 < pe < 25):
        return None
    ded_roe = roe * ratio
    if ded_roe <= 3:
        return None
    if ystz <= 5:
        return None
    if sjltz <= 11:
        return None
    peg = pe / sjltz
    if not (0.08 <= peg <= 1.9):
        return None
    return {"pe": round(pe, 2), "roe": round(ded_roe, 2), "ystz": round(ystz, 2),
            "sjltz": round(sjltz, 2), "peg": round(peg, 3)}

def pick_list(t, sort="peg", top_n=10):
    pc = POOL[t]["codes"]; rd = POOL[t]["rd"]
    prev = PREV[t]
    rows = []
    for code in pc:
        k = K.get(code)
        if not k:
            continue
        rec = k.get(prev)
        if not rec or rec[4] <= 0:
            continue
        m = metrics(code, rd, rec[1])
        if not m:
            continue
        rows.append((code, m))
    if sort == "peg":
        rows.sort(key=lambda x: x[1]["peg"])
    elif sort == "payout":
        pass  # 保持支付率降序
    elif sort == "roe":
        rows.sort(key=lambda x: -x[1]["roe"])
    elif sort == "pe":
        rows.sort(key=lambda x: x[1]["pe"])
    return rows[:top_n]

# ---------- 回测 ----------
def run(cfg=None):
    cfg = cfg or {}
    sort = cfg.get("sort", "peg")
    top_n = cfg.get("top_n", 10)
    fee_b = cfg.get("fee_buy", 0.0010)
    fee_s = cfg.get("fee_sell", 0.0015)
    limit_rule = cfg.get("limit_rule", True)
    days = [d for d in CAL if "2021-10-15" <= d <= "2026-12-25"]
    cash = float(cfg.get("capital", 1_000_000.0))
    pos = {}
    last_close = {}
    pending = set()
    nav_rows = []
    trades = []
    lists = {}
    prev_d = {}

    def rec_d(code, d):
        return K.get(code, {}).get(d)

    def open_px(code, d):
        r = rec_d(code, d)
        return r[0] if (r and r[4] > 0) else None

    def is_lu(code, d):
        # 是否涨停（按有交易日相邻记录计算的前收）
        p = PCT.get(code, {}).get(d)
        if p is None:
            return False
        return p >= thr(code) - 0.003

    def open_lu(code, d):
        # 开盘是否涨停（近似：开盘涨幅）
        k = K.get(code)
        r = k.get(d) if k else None
        if not r:
            return False
        ds = sorted(k.keys())
        # 找前一个有记录交易日
        # 为性能用 PCT 的前收
        idx = None
        # 简单：用 open/close(prev in dataset)
        return False  # placeholder replaced below

    # 预计算开盘涨跌幅
    OPCT = {}
    for code, k in K.items():
        ds = sorted(k.keys())
        p = {}
        for j in range(1, len(ds)):
            p[ds[j]] = k[ds[j]][0] / k[ds[j - 1]][1] - 1.0
        OPCT[code] = p

    def can_sell(code, d):
        r = rec_d(code, d)
        if not r or r[4] <= 0:
            return False
        p = OPCT.get(code, {}).get(d)
        if p is not None and p >= thr(code) - 0.003:
            return False
        return True

    def can_buy(code, d):
        r = rec_d(code, d)
        if not r or r[4] <= 0:
            return False
        p = OPCT.get(code, {}).get(d)
        if p is not None and p >= thr(code) - 0.003:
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

    def is_open_board(code, d1, d2):
        # d1=昨日 最高触及涨停但收盘未涨停; d2=前日
        k = K.get(code)
        if not k:
            return False
        r1 = k.get(d1); r2 = k.get(d2)
        if not r1 or not r2 or r2[1] <= 0:
            return False
        hi = r1[2] / r2[1] - 1.0
        cl = r1[1] / r2[1] - 1.0
        return hi >= thr(code) - 0.003 and cl < thr(code) - 0.003

    for i, d in enumerate(days):
        prev_d[d] = days[i - 1] if i > 0 else None

        # 更新 last_close（用当日收盘）
        for code in list(pos.keys()):
            r = rec_d(code, d)
            if r and r[4] > 0:
                last_close[code] = r[1]

        # A. 处理待卖（前日涨停顺延）
        for code in list(pending):
            if code not in pos:
                pending.discard(code); continue
            if i > 0 and is_lu(code, days[i - 1]):
                continue  # 昨日涨停，继续暂不卖
            if can_sell(code, d):
                sell(code, d, open_px(code, d), "pending_sell")
                pending.discard(code)
            # 否则停牌/开盘涨停 -> 继续等

        # B. 开板规则：前日涨停、昨日开板 -> 次日(今日)卖
        if limit_rule and i >= 2:
            d2, d1 = days[i - 2], days[i - 1]
            for code in list(pos.keys()):
                if code in pending:
                    continue
                if is_lu(code, d2) and is_open_board(code, d1, d2):
                    if can_sell(code, d):
                        sell(code, d, open_px(code, d), "kaiban")
                    else:
                        pending.add(code)

        sold_today = set(t["code"] for t in trades if t["date"] == d and t["side"] == "S")

        # 更新所有持仓的 last_close（含今日买入前）
        # C. 调仓日
        if d in REBAL:
            picks = pick_list(d, sort, top_n)
            new_list = [c for c, _ in picks]
            lists[d] = [dict(code=c, **m) for c, m in picks]

            # C1. 卖出不在名单的
            for code in list(pos.keys()):
                if code == "__cash__":
                    continue
                if code in new_list:
                    continue
                if code in pending:
                    continue
                if i > 0 and is_lu(code, days[i - 1]):
                    pending.add(code)
                    continue
                if can_sell(code, d):
                    sell(code, d, open_px(code, d), "rebalance_out")
                else:
                    pending.add(code)

            # C2. 等权再平衡（或仅买入新进标的）
            if new_list:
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
                target = investable / len(new_list)

                if not cfg.get("reweight", True):
                    for code in new_list:
                        if code in pos or code in sold_today:
                            continue
                        px = open_px(code, d)
                        if px is None or not can_buy(code, d):
                            continue
                        buy(code, d, px, min(target, cash), "rebalance_in")
                else:
                    buys = []
                    for code in new_list:
                        if code in sold_today:
                            continue
                        px = open_px(code, d)
                        if px is None:
                            continue
                        cur = pos.get(code, 0) * px
                        if cur < target * 0.995:
                            buys.append((code, px, target - cur))
                        elif cur > target * 1.005:
                            if code in pending:
                                continue
                            if not can_sell(code, d):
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

        # 日终估值
        for code in pos.keys():
            r = rec_d(code, d)
            if r and r[4] > 0:
                last_close[code] = r[1]
        val = cash
        for code, sh in pos.items():
            val += sh * last_close.get(code, 0.0)
        nav_rows.append((d, val, cash, len(pos)))

    return {"nav": nav_rows, "trades": trades, "lists": lists}

# ---------- 绩效 ----------
def perf(nav_rows, idx_key="hs300"):
    ds = [r[0] for r in nav_rows]
    v = [r[1] for r in nav_rows]
    n = len(v)
    total = v[-1] / v[0] - 1
    years = n / 243.0
    ann = (v[-1] / v[0]) ** (1 / years) - 1 if years > 0 else 0
    peak = v[0]; mdd = 0; mdd_d = ""
    for d, x in zip(ds, v):
        if x > peak: peak = x
        dd = x / peak - 1
        if dd < mdd: mdd = dd; mdd_d = d
    rets = [v[i] / v[i - 1] - 1 for i in range(1, n)]
    mu = sum(rets) / len(rets)
    sd = (sum((r - mu) ** 2 for r in rets) / len(rets)) ** 0.5
    vol = sd * (252 ** 0.5)
    sharpe = (ann - 0.02) / vol if vol > 0 else 0
    calmar = ann / abs(mdd) if mdd < 0 else 0
    # 月收益
    mv = {}
    for d, x in zip(ds, v):
        mv[d[:7]] = x
    ms = sorted(mv.keys())
    mrets = []
    for i in range(1, len(ms)):
        mrets.append(mv[ms[i]] / mv[ms[i - 1]] - 1)
    win = sum(1 for r in mrets if r > 0) / len(mrets) if mrets else 0
    # 年收益
    yv = {}
    for d, x in zip(ds, v):
        yv[d[:4]] = x
    ys = sorted(yv.keys())
    yrets = {}
    for i in range(1, len(ys)):
        yrets[ys[i]] = yv[ys[i]] / yv[ys[i - 1]] - 1
    # 基准
    b = {}
    if idx_key in IDX:
        ks = sorted(IDX[idx_key].keys())
        ks = [k for k in ks if k >= ds[0]]
        base0 = IDX[idx_key][ks[0]][1]
        bend = IDX[idx_key][ks[-1]][1]
        b = {"total": bend / base0 - 1, "ann": (bend / base0) ** (1 / (len(ks) / 252.0)) - 1}
        by = {}
        yk = {}
        for k in ks:
            yk[k[:4]] = IDX[idx_key][k][1]
        yy = sorted(yk.keys())
        for i in range(1, len(yy)):
            by[yy[i]] = yk[yy[i]] / yk[yy[i - 1]] - 1
        b["yearly"] = by
    return {"days": n, "start": ds[0], "end": ds[-1], "total": total, "ann": ann, "mdd": mdd,
            "mdd_date": mdd_d, "vol": vol, "sharpe": sharpe, "calmar": calmar, "month_win": win,
            "yearly": yrets, "bench": b,
            "nav_start": v[0], "nav_end": v[-1]}

if __name__ == "__main__":
    res = run({})
    nav = res["nav"]
    p = perf(nav)
    print(json.dumps(p, ensure_ascii=False, indent=1)[:2000])
    # 保存
    with open(os.path.join(RES, "equity.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f); w.writerow(["date", "nav", "cash", "n_pos"])
        for d, v, c, n in nav: w.writerow([d, round(v, 2), round(c, 2), n])
    with open(os.path.join(RES, "trades.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["date", "code", "side", "price", "shares", "amount", "reason"])
        w.writeheader(); w.writerows(res["trades"])
    json.dump(res["lists"], open(os.path.join(RES, "lists.json"), "w", encoding="utf-8"), ensure_ascii=False)
    print("trades", len(res["trades"]), "rebal lists", len(res["lists"]))
