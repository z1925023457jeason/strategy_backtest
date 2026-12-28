# -*- coding: utf-8 -*-
"""阶段15：下一季度（2027Q1）选股预演
用最新已披露财报（2026-09-30）+ 最新收盘价（2026-12-25）重算候选池与名单。
正式版应在 2026-12-31 收盘后、更新行情后重跑。
"""
import json, os, sys, datetime, statistics
from collections import defaultdict, Counter

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import importlib.util

spec = importlib.util.spec_from_file_location("op", os.path.join(HERE, "11_opt.py"))
op = importlib.util.module_from_spec(spec); spec.loader.exec_module(op)
bt = op.bt

T = "2027-01-04"          # 下一季首个交易日
RD = "2026-09-30"         # 最新已披露报告期
WIN = [2023, 2024, 2025]  # 近3个完整财年
CFG = {**op.BASE, "N": 10, "buffer": 15, "dy_min": 2.5, "peg_min": 0.2, "peg_max": 1.5,
       "weights": {"peg": 0.4, "dy": 0.3, "roe": 0.3}, "roe_min": 3, "ystz_min": 5,
       "ded_share_min": 0.8, "payout_min": 0.3, "payout_max": 1.0, "freq": "Q",
       "ind_cap": 0.30, "max_single": 0.10}


def latest_price(code):
    k = bt.K.get(code)
    if not k:
        return None, None
    ds = sorted(k)
    if not ds:
        return None, None
    return ds[-1], k[ds[-1]][1]


def build_pool():
    fin = bt.FIN_BY_CODE
    all_rds = sorted({rd for fbc in fin.values() for rd in fbc})
    # 首次出现报告期
    first_rd = {}
    for rd in all_rds:
        for c, fbc in fin.items():
            pass
    # 直接用 fin 目录重算 first_rd
    first_rd = {}
    for rd in all_rds:
        for c, fbc in fin.items():
            if rd in fbc and c not in first_rd:
                first_rd[c] = rd
    rows = [dict(fin[c][RD], SECURITY_CODE=c) for c in fin if RD in fin[c]]
    active = {}
    for r in rows:
        c = r["SECURITY_CODE"]
        if c[0] not in "036":
            continue
        if c.startswith(("688", "689")):
            continue
        name = r.get("SECURITY_NAME_ABBR") or ""
        market = r.get("TRADE_MARKET") or ""
        if "ST" in name or "退" in name or "风险警示" in market:
            continue
        fr = first_rd.get(c, RD)
        fd = datetime.date.fromisoformat(fr); td = datetime.date.fromisoformat(T)
        if (td - fd).days < 300 and fr > "2019-06-30":
            continue
        active[c] = r
    scored = []
    for c, r in active.items():
        e = op.EPS_FY.get(c, {}); cs = op.DIV.get(c, {})
        se = sum(e.get(y, 0.0) for y in WIN)
        sc = sum(cs.get(y, 0.0) for y in WIN)
        if se <= 0:
            continue
        scored.append((sc / se, c))
    scored.sort(reverse=True)
    n = max(1, int(len(scored) * 0.10))
    return active, scored, n


def main():
    active, scored, n = build_pool()
    pool = [c for _, c in scored[:n]]
    print("asof", T, "rd", RD, "win", WIN)
    print("active", len(active), "eligible", len(scored), "pool", len(pool))

    cands = []
    rej = Counter()
    for c in pool:
        ds, px = latest_price(c)
        if px is None or px <= 0:
            rej["无行情"] += 1; continue
        m = op.metrics(c, RD, px, WIN, CFG)
        if not m:
            rej["硬条件"] += 1; continue
        m["code"] = c; m["name"] = bt.FIN_BY_CODE[c][RD].get("SECURITY_NAME_ABBR", "")
        m["price"] = px; m["date"] = ds
        cands.append(m)
    print("通过硬条件", len(cands), "淘汰", dict(rej))
    if not cands:
        print("本期无合格标的，全部现金")
        return
    ranked = op.rank_codes([(m["code"], m) for m in cands], CFG)
    print("\n排名  代码       名称        行业         PE    PEG   股息率  扣非ROE 营收增 得分")
    for i, (c, d) in enumerate(ranked, 1):
        flag = "*" if i <= CFG["N"] else " "
        print(f"{flag}{i:>2}  {c}  {d['name']:<8} {d['ind']:<10} {d['pe']:>5.2f} {d['peg']:>5.2f} "
              f"{d['dy']:>5.2f}% {d['roe']:>5.1f}% {d['ystz']:>5.1f}% {d['score']:.3f}")
    print("\n合格数", len(ranked), "取前", min(CFG["N"], len(ranked)))
    json.dump({"date": T, "rd": RD, "win": WIN, "n_qual": len(ranked),
               "ranked": [{"code": c, **d} for c, d in ranked]},
              open(os.path.join(HERE, "results", "next_quarter_preview.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
