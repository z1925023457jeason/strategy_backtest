# -*- coding: utf-8 -*-
"""阶段9：汇总全部关键指标，输出 report_data.json"""
import json, os, importlib.util, statistics, collections, csv

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("bt", os.path.join(HERE, "06_backtest.py"))
bt = importlib.util.module_from_spec(spec); spec.loader.exec_module(bt)
RES = os.path.join(HERE, "results")

def yearly_from_nav(nav):
    yv = {}
    for d, v, c, n in nav:
        yv[d[:4]] = v
    ys = sorted(yv)
    out = {}
    if ys[0] == "2021":
        base = 1e6
        out["2021"] = yv["2021"] / base - 1
    for i in range(1, len(ys)):
        out[ys[i]] = yv[ys[i]] / yv[ys[i - 1]] - 1
    return out

def idx_yearly(key):
    yv = {}
    for d, v in bt.IDX[key].items():
        if d >= "2021-10-15":
            yv[d[:4]] = v[1]
    ys = sorted(yv)
    out = {"2021": yv["2021"] / bt.IDX[key]["2021-10-15"][1] - 1}
    for i in range(1, len(ys)):
        out[ys[i]] = yv[ys[i]] / yv[ys[i - 1]] - 1
    return out

def main():
    res = bt.run({})
    nav = res["nav"]
    p = bt.perf(nav)
    # 月度
    mv = {}
    for d, v, c, n in nav:
        mv[d[:7]] = v
    ms = sorted(mv)
    mrets = [(ms[i], mv[ms[i]] / mv[ms[i - 1]] - 1) for i in range(1, len(ms))]
    best = sorted(mrets, key=lambda x: -x[1])[:3]
    worst = sorted(mrets, key=lambda x: x[1])[:3]
    # 回撤区间
    peak = nav[0][1]; mdd = 0; seg = None; curve = []
    cur_peak_i = 0
    for i, (d, v, c, n) in enumerate(nav):
        if v > peak:
            peak = v; cur_peak_i = i
        dd = v / peak - 1
        if dd < mdd:
            mdd = dd; seg = (nav[cur_peak_i][0], d, cur_peak_i, i)
    post = [i for i in range(seg[3], len(nav)) if nav[i][1] >= nav[seg[2]][1]]
    rec = nav[post[0]][0] if post else None
    # 年度
    sy = yearly_from_nav(nav)
    pool = json.load(open(os.path.join(RES, "pool_benchmark.json"), encoding="utf-8")) if os.path.exists(os.path.join(RES, "pool_benchmark.json")) else []
    py = {}
    if pool:
        yv = {}
        for d, v, k in pool: yv[d[:4]] = v
        ys = sorted(yv)
        py["2021"] = yv["2021"] / 1.0 - 1 if ys[0] == "2021" else None
        for i in range(1, len(ys)): py[ys[i]] = yv[ys[i]] / yv[ys[i - 1]] - 1
    data = {
        "perf": {k: p[k] for k in ("total", "ann", "mdd", "vol", "sharpe", "calmar", "month_win", "start", "end", "days")},
        "mdd_seg": {"peak": seg[0], "trough": seg[1], "recover": rec},
        "best_months": [(a, round(b, 4)) for a, b in best],
        "worst_months": [(a, round(b, 4)) for a, b in worst],
        "n_months": len(mrets),
        "strategy_yearly": {k: round(v, 4) for k, v in sy.items()},
        "pool_yearly": {k: round(v, 4) for k, v in py.items() if v is not None},
        "pool_total": round(pool[-1][1] - 1, 4) if pool else None,
        "pool_ann": round((pool[-1][1]) ** (243.0 / p["days"]) - 1, 4) if pool else None,
        "hs300_yearly": {k: round(v, 4) for k, v in idx_yearly("hs300").items()},
        "zzqz_yearly": {k: round(v, 4) for k, v in idx_yearly("zzqz").items()},
        "zzhl_yearly": {k: round(v, 4) for k, v in idx_yearly("zzhl").items()},
        "bench": {"hs300_total": round(p["bench"]["total"], 4), "hs300_ann": round(p["bench"]["ann"], 4)},
        "trades": len(res["trades"]),
        "avg_pos": round(sum(x[3] for x in nav) / len(nav), 2),
        "reasons": dict(collections.Counter((t["reason"] + "_" + t["side"]) for t in res["trades"])),
    }
    # 指数总收益
    for key, tag in (("zzqz", "zzqz"), ("zzhl", "zzhl")):
        ks = sorted([d for d in bt.IDX[key] if d >= nav[0][0]])
        r = bt.IDX[key][ks[-1]][1] / bt.IDX[key][ks[0]][1] - 1
        data["bench"][tag + "_total"] = round(r, 4)
        data["bench"][tag + "_ann"] = round((1 + r) ** (243.0 / len(ks)) - 1, 4)
    # 变体
    if os.path.exists(os.path.join(RES, "variants.json")):
        data["variants"] = json.load(open(os.path.join(RES, "variants.json"), encoding="utf-8"))
    if os.path.exists(os.path.join(RES, "profile.json")):
        data["profile"] = json.load(open(os.path.join(RES, "profile.json"), encoding="utf-8"))
    json.dump(data, open(os.path.join(RES, "report_data.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(data, ensure_ascii=False, indent=1))

    # 净值序列（用于图表，按周采样 + 全部月末）
    eq = []
    for d, v, c, n in nav:
        eq.append([d, round(v / 1e6, 4)])
    json.dump(eq, open(os.path.join(RES, "nav_series.json"), "w"))

if __name__ == "__main__":
    main()
