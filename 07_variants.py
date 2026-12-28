# -*- coding: utf-8 -*-
"""阶段7：敏感性变体 + 归因 + 持仓画像"""
import json, os, sys, statistics, csv, collections
import importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("bt", os.path.join(HERE, "06_backtest.py"))
bt = importlib.util.module_from_spec(spec); spec.loader.exec_module(bt)

RES = os.path.join(HERE, "results")
os.makedirs(RES, exist_ok=True)

def summarize(tag, cfg):
    res = bt.run(cfg)
    p = bt.perf(res["nav"])
    # 换手
    trades = res["trades"]
    buy_amt = sum(t["amount"] for t in trades if t["side"] == "B")
    sell_amt = sum(t["amount"] for t in trades if t["side"] == "S")
    avg_nav = sum(x[1] for x in res["nav"]) / len(res["nav"])
    years = len(res["nav"]) / 243.0
    turn = (buy_amt + sell_amt) / 2 / avg_nav / years
    out = {"tag": tag, "ann": round(p["ann"], 4), "total": round(p["total"], 4),
           "mdd": round(p["mdd"], 4), "vol": round(p["vol"], 4), "sharpe": round(p["sharpe"], 3),
           "calmar": round(p["calmar"], 3), "month_win": round(p["month_win"], 3),
           "turnover_1way": round(turn, 2), "n_trades": len(trades),
           "yearly": {k: round(v, 4) for k, v in p["yearly"].items()},
           "avg_pos": round(sum(x[3] for x in res["nav"]) / len(res["nav"]), 2)}
    print(json.dumps(out, ensure_ascii=False))
    return out, res

def main():
    variants = [
        ("main_peg", {}),
        ("sort_payout", {"sort": "payout"}),
        ("sort_roe", {"sort": "roe"}),
        ("sort_pe", {"sort": "pe"}),
        ("no_limit_rule", {"limit_rule": False}),
        ("zero_fee", {"fee_buy": 0.0, "fee_sell": 0.0}),
        ("high_fee", {"fee_buy": 0.002, "fee_sell": 0.003}),
        ("top5", {"top_n": 5}),
        ("top20", {"top_n": 20}),
        ("no_reweight", {"reweight": False}),
    ]
    allout = []
    main_res = None
    for tag, cfg in variants:
        o, res = summarize(tag, cfg)
        allout.append(o)
        if tag == "main_peg":
            main_res = res
    json.dump(allout, open(os.path.join(RES, "variants.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

    # ---- 持仓画像（主策略）----
    lists = main_res["lists"]
    ind = collections.Counter()
    n_codes = collections.Counter()
    all_picks = []
    for d, rows in lists.items():
        for r in rows:
            c = r["code"]
            n_codes[c] += 1
            all_picks.append((d, c, r["pe"], r["roe"], r["ystz"], r["sjltz"], r["peg"]))
            fr = bt.FIN_BY_CODE.get(c, {})
            rd = bt.POOL[d]["rd"]
            row = fr.get(rd, {})
            ind[row.get("PUBLISHNAME", "?")] += 1
    print("\n行业分布 top15:", ind.most_common(15))
    print("出现次数 top15:", [(c, n) for c, n in n_codes.most_common(15)])
    print("平均指标:", {k: round(statistics.mean(x[i] for x in all_picks), 2) for i, k in [(2, "pe"), (3, "roe"), (4, "ystz"), (5, "sjltz"), (6, "peg")]})
    # 名单数量
    print("名单数分布:", collections.Counter(len(v) for v in lists.values()))
    # 交易原因
    print("交易原因:", collections.Counter((t["reason"], t["side"]) for t in main_res["trades"]))
    # 基准
    print("\n指数同期表现:")
    for k in ("hs300", "zzqz", "zzhl"):
        x = bt.IDX.get(k, {})
        ks = sorted([d for d in x if d >= main_res["nav"][0][0]])
        if ks:
            r = x[ks[-1]][1] / x[ks[0]][1] - 1
            print(" ", k, round(r, 4), "ann", round((1 + r) ** (243.0 / len(ks)) - 1, 4))

    # 保存主策略持仓记录 csv
    with open(os.path.join(RES, "picks.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f); w.writerow(["rebal_date", "code", "pe", "ded_roe", "ystz", "sjltz", "peg"])
        w.writerows(all_picks)
    json.dump({"industry": ind.most_common(30), "freq": n_codes.most_common(30)},
              open(os.path.join(RES, "profile.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)

if __name__ == "__main__":
    main()
