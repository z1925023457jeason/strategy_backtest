# -*- coding: utf-8 -*-
"""阶段13：导出原型数据
- 共享：候选池（全部指标+淘汰原因）、基准、期次基础信息
- 变体：持股上限 N ∈ {5,8,10,15,20} 各跑一次完整回测，导出成交/持仓/净值
- 每个持仓快照追加：期末价、期间收益、收益贡献、退出原因（供「周期」页使用）
"""
import json, os, csv, importlib.util
from collections import defaultdict, OrderedDict

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("op", os.path.join(HERE, "11_opt.py"))
op = importlib.util.module_from_spec(spec); spec.loader.exec_module(op)
bt = op.bt

DATA = os.path.join(HERE, "data")
RES = os.path.join(HERE, "results")

CFG_BASE = {"freq": "Q", "weights": {"peg": 0.4, "dy": 0.3, "roe": 0.3},
            "pe_max": 25, "roe_min": 3, "ystz_min": 5, "ded_share_min": 0.8,
            "peg_min": 0.2, "peg_max": 1.5, "g_cap": 100, "payout_min": 0.3, "payout_max": 1.0,
            "dy_min": 2.5, "ind_cap": 0.30, "max_single": 0.10,
            "block_limitup_buy": True, "block_limitdown_sell": True}
FEE_B, FEE_S = 0.0010, 0.0015
VARIANTS = [5, 8, 10, 15, 20]

lists = json.load(open(os.path.join(RES, "improved_lists.json"), encoding="utf-8"))
periods_dates = sorted(lists)
K = op.K

# 流通市值（可选规则「流通市值下限」的试算数据；来自 data/mktcap.json，缺失则为 None）
try:
    _mkt_doc = json.load(open(os.path.join(DATA, "mktcap.json"), encoding="utf-8"))
    MKT_CAP = _mkt_doc.get("data") or {}
    MKT_AS_OF = _mkt_doc.get("updated")
except Exception:
    MKT_CAP = {}
    MKT_AS_OF = None


def name_of(code):
    fbc = op.FIN_BY_CODE.get(code)
    if fbc:
        for rd, r in fbc.items():
            if r.get("SECURITY_NAME_ABBR"):
                return r["SECURITY_NAME_ABBR"]
    return code


def r6(v):
    return None if v is None else round(float(v), 6)


NAME_IDX = {}; IND_IDX = {}; NAMES = []; INDS = []


def nid(n):
    if n not in NAME_IDX:
        NAME_IDX[n] = len(NAMES); NAMES.append(n)
    return NAME_IDX[n]


def iid(n):
    if n not in IND_IDX:
        IND_IDX[n] = len(INDS); INDS.append(n)
    return IND_IDX[n]


def compute_raw(code, rd, price, win):
    """无门槛地算出全部指标；返回 dict，不可算的字段为 None"""
    fbc = op.FIN_BY_CODE.get(code)
    row = fbc.get(rd) if fbc else None
    out = {"pe": None, "roe": None, "ystz": None, "g": None, "peg": None,
           "dy": None, "payout": None, "deds": None, "npneg": 0, "miss": 1,
           "reject": "NO_FIN", "ind": (row or {}).get("PUBLISHNAME") or "?"}
    if not row:
        return out
    eps = row.get("BASIC_EPS"); ded = row.get("DEDUCT_BASIC_EPS")
    roe = row.get("WEIGHTAVG_ROE"); ystz = row.get("YSTZ"); sjltz = row.get("SJLTZ")
    if eps is None or roe is None or ystz is None or sjltz is None or eps <= 0:
        return out
    if rd.endswith("12-31"):
        ttm_eps = eps
    else:
        y = int(rd[:4]); mmdd = rd[4:]
        a = fbc.get("%d-12-31" % (y - 1), {}).get("BASIC_EPS")
        b = fbc.get("%d%s" % (y - 1, mmdd), {}).get("BASIC_EPS")
        if a is None or b is None:
            return out
        ttm_eps = eps + a - b
    if ttm_eps <= 0:
        out["reject"] = "EPS_NEG"
        return out
    pe = price / ttm_eps
    out["pe"] = r6(pe)
    out["ystz"] = r6(ystz)
    out["npneg"] = 1 if sjltz <= 0 else 0
    ratio = None
    if ded is not None:
        ratio = ded / eps
    else:
        iv = op.INCOME.get(rd, {}).get(code)
        if iv and iv[0] and iv[0] > 0 and iv[1] is not None:
            ratio = iv[1] / iv[0]
    if ratio is None:
        return out
    ded_roe = roe * ratio
    out["roe"] = r6(ded_roe)

    np0 = op.ttm(code, rd, 0); dn0 = op.ttm(code, rd, 1)
    y1 = "%d-%s" % (int(rd[:4]) - 1, rd[5:])
    np1 = op.ttm(code, y1, 0); dn1 = op.ttm(code, y1, 1)
    ok_inc = None not in (np0, dn0, np1, dn1) and np0 > 0 and dn0 > 0 and dn1 > 0
    if ok_inc:
        out["deds"] = r6(dn0 / np0)
        g = dn0 / dn1 - 1.0
        out["g"] = r6(g * 100)
        g_eff = min(g * 100, CFG_BASE["g_cap"])
        out["peg"] = r6(pe / g_eff) if g_eff > 0 else None

    cs = op.DIV.get(code, {})
    div_sum = sum(cs.get(yy, 0.0) for yy in win)
    eps_sum = sum(op.EPS_FY.get(code, {}).get(yy, 0.0) for yy in win)
    if eps_sum > 0:
        out["payout"] = r6(div_sum / eps_sum)
        out["dy"] = r6((div_sum / 3.0) / price * 100.0)

    if not (0 < pe < CFG_BASE["pe_max"]):
        out["reject"] = "PE_RANGE"
    elif ded_roe <= CFG_BASE["roe_min"]:
        out["reject"] = "ROE_LOW"
    elif ystz <= CFG_BASE["ystz_min"]:
        out["reject"] = "YSTZ_LOW"
    elif sjltz <= 0:
        out["reject"] = "NP_NEG"
    elif not ok_inc:
        out["reject"] = "NO_FIN"
    elif out["deds"] < CFG_BASE["ded_share_min"]:
        out["reject"] = "DEDS_LOW"
    elif g <= 0:
        out["reject"] = "G_NEG"
    elif out["peg"] is None or not (CFG_BASE["peg_min"] <= pe / g_eff <= CFG_BASE["peg_max"]):
        out["reject"] = "PEG_RANGE"
    elif eps_sum <= 0:
        out["reject"] = "NO_FIN"
    elif not (CFG_BASE["payout_min"] <= div_sum / eps_sum <= CFG_BASE["payout_max"]):
        out["reject"] = "PAYOUT_RANGE"
    elif out["dy"] < CFG_BASE["dy_min"]:
        out["reject"] = "DY_LOW"
    else:
        out["reject"] = ""
        out["miss"] = 0
    return out


# ---------- 共享：每期候选 ----------
periods = []
cands = OrderedDict()
prev_chosen = []
mismatch = 0
for t in periods_dates:
    rd = op.POOL[t]["rd"]; prev = op.PREV[t]; win = op.POOL[t]["win"]
    row = lists[t]
    order = {r["code"]: (i + 1, r["score"]) for i, r in enumerate(row["picks"])}
    recs = []
    npass = 0
    for c in op.POOL[t]["codes"]:
        rec = K.get(c, {}).get(prev)
        if not rec or rec[4] <= 0:
            continue
        raw = compute_raw(c, rd, rec[1], win)
        pass3 = 0; rk = None; sc = None
        if raw["reject"] == "":
            pass3 = 1; npass += 1
            rk, sc = order.get(c, (None, None))
        recs.append([c, nid(name_of(c)), iid(raw["ind"]),
                     raw["pe"], raw["roe"], raw["ystz"], raw["g"], raw["dy"], raw["payout"], raw["deds"],
                     raw["npneg"], raw["miss"], raw["reject"], pass3, rk, sc,
                     (MKT_CAP.get(c) or {}).get("float_mcap")])
    if npass != row["n_qual"]:
        mismatch += 1
        print("MISMATCH", t, npass, row["n_qual"])
    cands[t] = recs
    periods.append({"d": t, "sig": prev, "rd": rd, "win": win,
                    "n_pool": len(recs), "n_qual": row["n_qual"]})
print("pass count mismatch:", mismatch)

# 基准（与 v3 相同的交易日历，取自 10 万点变体任一日历）


def close_at(code, d):
    k = K.get(code)
    if not k:
        return None
    if d in k:
        return k[d][1]
    ds = [x for x in k if x <= d]
    return k[max(ds)][1] if ds else None


def open_at(code, d):
    k = K.get(code)
    if not k:
        return None
    r = k.get(d)
    if r and r[4] > 0:
        return r[0]
    return close_at(code, d)


# ---------- 各持股上限变体 ----------
variants = {}
nav_dates_ref = None
bench = None
pool_eq = None

for N in VARIANTS:
    cfg = dict(CFG_BASE); cfg["N"] = N; cfg["buffer"] = int(N * 1.5)
    res = op.run(cfg)
    nav_rows = res["nav"]
    nav_dates = [r[0] for r in nav_rows]
    raw = [round(r[1], 2) for r in nav_rows]
    cash_s = [round(r[2], 2) for r in nav_rows]
    npos = [r[3] for r in nav_rows]
    idx_of = {d: i for i, d in enumerate(nav_dates)}

    # 成交
    trades = OrderedDict()
    flat_trades = []
    for t in res["trades"]:
        d = t["date"]
        rec = [t["code"], nid(name_of(t["code"])), t["side"], round(t["price"], 3),
               int(t["shares"]), round(t["amount"], 2), t["reason"]]
        trades.setdefault(d, []).append(rec)
        flat_trades.append((d, t["code"], t["side"], t["shares"], t["price"], t["reason"]))

    # 持仓快照（每个调仓日收盘）+ 期间表现
    rdates = sorted(res["lists"])
    shares = defaultdict(int)
    basis = defaultdict(float)
    open_date = {}
    tr_by_date = defaultdict(list)
    for t in res["trades"]:
        tr_by_date[t["date"]].append(t)

    holdings = OrderedDict()
    for i, d in enumerate(nav_dates):
        for r in tr_by_date.get(d, []):
            c = r["code"]; side = r["side"]; sh = int(r["shares"]); amt = float(r["amount"])
            if side == "B":
                if shares[c] == 0:
                    open_date[c] = d
                shares[c] += sh
                basis[c] += amt + amt * FEE_B
            else:
                if shares[c] > 0:
                    basis[c] -= basis[c] * (sh / shares[c])
                shares[c] -= sh
                if shares[c] <= 0:
                    shares[c] = 0; basis[c] = 0.0; open_date.pop(c, None)
        if d in res["lists"]:
            total = raw[i]
            hs = []
            for c, sh in shares.items():
                if sh <= 0:
                    continue
                px = close_at(c, d) or 0.0
                mv = sh * px
                avg = basis[c] / sh if sh else 0.0
                hs.append([c, nid(name_of(c)), sh, round(avg, 3), round(px, 3), round(mv, 1),
                           round((px / avg - 1) * 100, 1) if avg else 0.0,
                           round(mv / total * 100, 1), d, open_date.get(c, d)])
            hs.sort(key=lambda x: -x[5])
            holdings[d] = hs

    # 每期区间：调仓日 → 下一调仓日前一日
    ends = {}
    for j, d in enumerate(rdates):
        if j + 1 < len(rdates):
            ends[d] = nav_dates[idx_of[rdates[j + 1]] - 1]
        else:
            ends[d] = nav_dates[-1]

    # 追加：期初价 / 期末价 / 期间收益 / 贡献 / 退出信息
    # 区间口径：第 i 期 = 调仓日 d_i 开盘至下一调仓日前一交易日收盘；
    # 收益起点为调仓日前一交易日收盘（首期为建仓日收盘），因此首期不含建仓日当天涨跌
    for j, d in enumerate(rdates):
        e = ends[d]
        base_idx = idx_of[d] if j == 0 else idx_of[d] - 1
        nav0 = raw[base_idx]
        prev_d = nav_dates[idx_of[d] - 1] if j > 0 else None
        next_rd = rdates[j + 1] if j + 1 < len(rdates) else None
        for h in holdings.get(d, []):
            c = h[0]; sh0 = h[2]
            if j == 0:
                px0 = close_at(c, d)
            elif h[9] == d:
                px0 = open_at(c, d)
            else:
                px0 = close_at(c, prev_d)
            px0 = px0 or h[4]
            px1 = close_at(c, e) or px0
            ret = (px1 / px0 - 1) * 100 if px0 else 0.0
            contrib = (px1 - px0) * sh0 / nav0 * 100 if nav0 else 0.0
            # 退出：从快照日之后按成交顺序推演
            sh = sh0; ex_reason = ""; ex_date = ""; ex_px = 0.0; trimmed = False
            for (td, tc, tside, tsh, tpx, treason) in flat_trades:
                if tc != c or td <= d:
                    continue
                if tside == "S":
                    sh -= tsh
                    if sh <= 0:
                        ex_reason = treason; ex_date = td; ex_px = tpx
                        break
                    if next_rd and td == next_rd:
                        trimmed = True
                else:
                    sh += tsh
            if not ex_reason and trimmed:
                ex_reason = "trim"
            h.extend([round(px1, 3), round(ret, 1), round(contrib, 2), ex_reason, ex_date, round(ex_px, 3), round(px0, 3)])

    # 持仓理由
    hold_detail = {}
    for t, hs in holdings.items():
        idx = {r[0]: r for r in cands[t]}
        for h in hs:
            c = h[0]
            r = idx.get(c)
            hold_detail.setdefault(t, {})[c] = {
                "rank": r[14] if r else None, "score": r[15] if r else None,
                "passed": bool(r[13]) if r else False,
                "reject": r[12] if r else "NO_FIN",
                "n_qual": lists[t]["n_qual"],
                "first_buy": h[9],
                "n_buy": sum(1 for x in res["trades"] if x["code"] == c and x["side"] == "B" and x["date"] <= t),
                "n_sell": sum(1 for x in res["trades"] if x["code"] == c and x["side"] == "S" and x["date"] <= t),
            }

    chosen = {d: res["lists"][d]["chosen"] for d in res["lists"]}
    variants[str(N)] = {"chosen": chosen, "trades": trades, "holdings": holdings,
                        "hold_detail": hold_detail,
                        "nav": {"raw": raw, "cash": cash_s, "npos": npos}}
    print("variant N=%d: trades %d, periods %d, final nav %.0f" % (N, len(res["trades"]), len(holdings), raw[-1]))

    if nav_dates_ref is None:
        nav_dates_ref = nav_dates
        # 基准
        IDX = bt.IDX
        bench = {}
        for key in ("hs300", "zzqz", "zzhl"):
            ser = IDX[key]
            base = None; vals = []; last = None
            for d in nav_dates:
                if d in ser:
                    last = ser[d][1]
                if base is None:
                    base = last if last is not None else 1.0
                vals.append(round(last / base, 4) if last else None)
            firstv = next((x for x in vals if x is not None), 1.0)
            bench[key] = [v if v is not None else firstv for v in vals]
        pool_b = json.load(open(os.path.join(RES, "pool_benchmark.json"), encoding="utf-8"))
        pool_eq = [["2021-10-15", 1.0]] + [[d, round(v, 4)] for d, v, n in pool_b]

# ---------- 与 v3 基线核对（N=10） ----------
v10 = variants["10"]
eq = list(csv.DictReader(open(os.path.join(RES, "improved_equity.csv"), encoding="utf-8-sig")))
base_nav = [float(r["nav"]) for r in eq]
diff_nav = max(abs(a - b) for a, b in zip(v10["nav"]["raw"], base_nav))
chosen_diff = sum(1 for d in periods_dates if v10["chosen"].get(d) != lists[d]["chosen"])
tr = list(csv.DictReader(open(os.path.join(RES, "improved_trades.csv"), encoding="utf-8-sig")))
n_tr = sum(len(x) for x in v10["trades"].values())
print("v10 check: max nav diff %.4f, chosen period diffs %d, trades %d vs %d" % (diff_nav, chosen_diff, n_tr, len(tr)))

out = {
    "meta": {"data_as_of": nav_dates_ref[-1], "report_as_of": periods[-1]["rd"],
             "init_cash": 1000000, "fee_buy": FEE_B, "fee_sell": FEE_S,
             "default_N": 10, "variant_list": VARIANTS, "rule_version": "v3",
             "n_days": len(nav_dates_ref), "mktcap_as_of": MKT_AS_OF},
    "names": NAMES, "inds": INDS,
    "periods": periods,
    "cands": cands,
    "variants": variants,
    "nav_dates": nav_dates_ref,
    "bench": bench,
    "pool_eq": pool_eq,
}

dst = os.path.join(RES, "prototype_data.json")
json.dump(out, open(dst, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
print("saved", dst, round(os.path.getsize(dst) / 1024), "KB")
print("periods", len(periods), "cands total", sum(len(v) for v in cands.values()))
