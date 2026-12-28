# -*- coding: utf-8 -*-
"""阶段8：归因分析（个股贡献、红利池等权基准、幸存者偏差检查）"""
import json, os, importlib.util, collections, statistics

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("bt", os.path.join(HERE, "06_backtest.py"))
bt = importlib.util.module_from_spec(spec); spec.loader.exec_module(bt)
RES = os.path.join(HERE, "results")

def pool_benchmark():
    """红利候选池（前10%）等权持有，月度再平衡，不含费用"""
    days = bt.REBAL
    # 每个调仓区间：从调仓日开盘到下一调仓日开盘
    nav = 1.0
    curve = []
    for i in range(len(days) - 1):
        d0, d1 = days[i], days[i + 1]
        rets = []
        for code in bt.POOL[d0]["codes"]:
            k = bt.K.get(code)
            if not k:
                continue
            a = k.get(d0); b = k.get(d1)
            if not a or not b or a[0] <= 0 or a[4] <= 0 or b[4] <= 0:
                continue
            rets.append(b[0] / a[0] - 1)
        if rets:
            nav *= (1 + sum(rets) / len(rets))
        curve.append((d1, nav, len(rets)))
    return curve

def main():
    res = bt.run({})
    nav = res["nav"]
    # 个股贡献：按持仓期间市值变化归因（简化：按日收益贡献）
    # 用 pos 追踪不可得，直接从 trades 配对 FIFO 算单笔盈亏
    trades = res["trades"]
    lots = collections.defaultdict(list)  # code -> list of [shares, cost]
    realized = []  # (code, pnl)
    for t in trades:
        c = t["code"]
        if t["side"] == "B":
            lots[c].append([t["shares"], t["amount"]])
        else:
            sh = t["shares"]; amt = t["amount"]
            pnl = amt
            left = sh
            while left > 0 and lots[c]:
                lot = lots[c][0]
                take = min(left, lot[0])
                cost_part = lot[1] * take / lot[0]
                pnl -= cost_part
                lot[0] -= take; lot[1] -= cost_part; left -= take
                if lot[0] <= 0: lots[c].pop(0)
            realized.append((c, pnl, t["date"], t["reason"]))
    by_code = collections.defaultdict(float)
    for c, pnl, d, r in realized:
        by_code[c] += pnl
    # 期末持仓浮盈
    final_nav = nav[-1][1]
    unreal = final_nav - sum(t["amount"] for t in trades if t["side"] == "B") + sum(t["amount"] for t in trades if t["side"] == "S")
    print("已实现+浮盈合计(粗略):", round(sum(by_code.values()) + unreal, 0))
    top = sorted(by_code.items(), key=lambda x: -x[1])[:15]
    bot = sorted(by_code.items(), key=lambda x: x[1])[:10]
    print("盈利贡献 TOP15:", [(c, round(v)) for c, v in top])
    print("亏损贡献 TOP10:", [(c, round(v)) for c, v in bot])
    print("盈利股票数/亏损股票数:", sum(1 for v in by_code.values() if v > 0), sum(1 for v in by_code.values() if v < 0))
    print("交易原因盈亏:", {r: round(sum(v for c, v, d, rr in realized if rr == r), 0) for r in set(x[3] for x in realized)})

    # 红利池等权基准
    pb = pool_benchmark()
    if pb:
        tot = pb[-1][1] - 1
        n = len([x for x in nav if x[0] >= pb[0][0]])
        print("红利池等权累计:", round(tot, 4), "年化:", round((1 + tot) ** (243.0 / n) - 1, 4))
        # 逐年
        yv = {}
        for d, v, k in pb: yv[d[:4]] = v
        ys = sorted(yv)
        print("红利池分年:", {ys[i]: round(yv[ys[i]] / yv[ys[i-1]] - 1, 4) for i in range(1, len(ys))})
        json.dump(pb, open(os.path.join(RES, "pool_benchmark.json"), "w", encoding="utf-8"))

    # 幸存者偏差：每期 active 池中，最新一期已不存在的代码（退市/被并）
    latest = set(bt.FIN[max(bt.FIN.keys())].keys())
    all_active = set()
    for t, v in bt.POOL.items():
        rd = v["rd"]
        # 该期报告中的所有股票
        all_active |= set(bt.FIN_BY_CODE.keys())
    # 历史期出现而最新期不存在的 A 股代码数
    hist = set()
    for rd in bt.FIN:
        if rd <= "2024-06-30":
            hist |= set(bt.FIN[rd].keys())
    gone = hist - latest
    print("历史(<=2024H1)出现而最新期消失的代码数:", len(gone), "样本:", sorted(gone)[:10])
    # 池子中包含 later-gone 的
    pool_gone = 0
    for t, v in bt.POOL.items():
        pool_gone += len(set(v["codes"]) & gone)
    print("候选池中出现的已消失代码次数:", pool_gone)

if __name__ == "__main__":
    main()
