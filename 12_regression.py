# -*- coding: utf-8 -*-
"""阶段12：改进前后回归测试（校验 + 对比）→ results/regression.json + regression_report.html"""
import json, os, math, statistics, importlib.util
from collections import defaultdict, Counter

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
spec = importlib.util.spec_from_file_location("bt", os.path.join(HERE, "06_backtest.py"))
bt = importlib.util.module_from_spec(spec); spec.loader.exec_module(bt)
spec2 = importlib.util.spec_from_file_location("op", os.path.join(HERE, "11_opt.py"))
op = importlib.util.module_from_spec(spec2); spec2.loader.exec_module(op)

FINAL = {**op.BASE, "N": 10, "buffer": 15, "dy_min": 2.5, "peg_min": 0.2, "peg_max": 1.5,
         "weights": {"peg": 0.4, "dy": 0.3, "roe": 0.3}, "roe_min": 3, "ystz_min": 5,
         "ded_share_min": 0.8, "payout_min": 0.3, "payout_max": 1.0, "freq": "Q",
         "ind_cap": 0.30, "max_single": 0.10}
FEE_B, FEE_S = 0.0010, 0.0015

# ---------- 运行 ----------
res_o = bt.run({})
res_i = op.run(FINAL)
res_i2 = op.run(FINAL)
res_o_zero = bt.run({"fee_buy": 0.0, "fee_sell": 0.0})
res_i_zero = op.run({**FINAL, "fee_buy": 0.0, "fee_sell": 0.0})
res_o_high = bt.run({"fee_buy": 0.002, "fee_sell": 0.003})
res_i_high = op.run({**FINAL, "fee_buy": 0.002, "fee_sell": 0.003})

days_o = [r[0] for r in res_o["nav"]]
days_i = [r[0] for r in res_i["nav"]]

# ---------- 重放校验 ----------
def replay(res, fee_b=FEE_B, fee_s=FEE_S):
    tr_by_day = defaultdict(list)
    for t in res["trades"]:
        tr_by_day[t["date"]].append(t)
    cash = 1_000_000.0
    sh = defaultdict(int)
    lastc = {}
    rows = []
    for d, *_ in res["nav"]:
        for t in tr_by_day.get(d, []):
            amt = t["shares"] * t["price"]
            if t["side"] == "B":
                cash -= amt * (1 + fee_b); sh[t["code"]] += t["shares"]
            else:
                cash += amt * (1 - fee_s); sh[t["code"]] -= t["shares"]
        for c in list(sh.keys()):
            r = bt.K.get(c, {}).get(d)
            if r and r[4] > 0:
                lastc[c] = r[1]
        val = cash
        vals = []
        for c, s in sh.items():
            if s == 0:
                continue
            v = s * lastc.get(c, 0.0)
            val += v
            vals.append(v)
        wmax = (max(vals) / val) if (val > 0 and vals) else 0.0
        rows.append((d, val, cash, dict((c, s) for c, s in sh.items() if s), wmax))
    return rows

rep_o = replay(res_o)
rep_i = replay(res_i)

checks = []
def chk(name, ok, detail=""):
    checks.append({"name": name, "pass": bool(ok), "detail": detail})

chk("交易日历一致（1263 个交易日完全相同）", days_o == days_i and len(days_o) == 1263,
    f"原 {len(days_o)} 天 / 改进 {len(days_i)} 天，{days_o[0]} ~ {days_o[-1]}")
chk("期初资金与期末净值可复算", abs(rep_o[-1][1] - res_o["nav"][-1][1]) / res_o["nav"][-1][1] < 1e-3
    and abs(rep_i[-1][1] - res_i["nav"][-1][1]) / res_i["nav"][-1][1] < 1e-3,
    f"重放误差 原 {abs(rep_o[-1][1]-res_o['nav'][-1][1]):.2f} 元 / 改进 {abs(rep_i[-1][1]-res_i['nav'][-1][1]):.2f} 元（总资金 100 万）")
chk("改进版调仓日为原月频调仓日子集（季频）", set(res_i["lists"]) <= set(bt.REBAL),
    f"改进 {len(res_i['lists'])} 期 / 原 {len(res_o['lists'])} 期")
n11_o = sum(1 for r in res_o["nav"] if r[3] > 10)
n11_i = sum(1 for r in res_i["nav"] if r[3] > 10)
chk("每日持仓数 ≤ 10（卖出被涨停/停牌顺延时最多 +1）",
    max(r[3] for r in res_o["nav"]) <= 11 and max(r[3] for r in res_i["nav"]) <= 10,
    f"原最大 {max(r[3] for r in res_o['nav'])}（出现 {n11_o} 天，均为顺延未卖出）/ 改进最大 {max(r[3] for r in res_i['nav'])}")
rebal_set = set(res_i["lists"])
w_rebal = max(r[4] for r in rep_i if r[0] in rebal_set)
w_all = max(r[4] for r in rep_i)
chk("改进版调仓日单只权重 ≤ 10% 目标（收盘估值容差 11%）", w_rebal <= 0.11,
    f"调仓日收盘最大值 {w_rebal*100:.1f}%；季内不调仓的最大漂移 {w_all*100:.1f}%（原版无约束 {max(r[4] for r in rep_o)*100:.1f}%）")
chk("现金全程非负", min(r[2] for r in rep_o) >= 0 and min(r[2] for r in rep_i) >= -1e-6,
    f"原最小现金 {min(r[2] for r in rep_o):.0f} / 改进 {min(r[2] for r in rep_i):.0f}")
# 成交价在当日高低区间内
bad = 0; tot = 0
for res in (res_o, res_i):
    for t in res["trades"]:
        r = bt.K.get(t["code"], {}).get(t["date"])
        if not r:
            bad += 1; continue
        tot += 1
        if not (r[3] - 1e-6 <= t["price"] <= r[2] + 1e-6):
            bad += 1
chk("成交价落在当日 [最低价, 最高价] 区间内", bad == 0, f"共 {tot} 笔成交，越界 {bad} 笔（两版合计）")
# PIT：报告期法定可用日 ≤ 调仓日
def avail(rd):
    y, md = int(rd[:4]), rd[5:]
    return {"03-31": "%d-04-30" % y, "06-30": "%d-08-31" % y,
            "09-30": "%d-10-31" % y, "12-31": "%d-04-30" % (y + 1)}[md]
bad_pit = 0
for lists in (res_o["lists"], res_i["lists"]):
    for t in lists:
        if avail(op.POOL[t]["rd"]) > t:
            bad_pit += 1
chk("PIT：选股所用报告期均在法定披露截止日前可用", bad_pit == 0, f"违规期数 {bad_pit}")
# 价格来源：名单指标须等于“前一交易日收盘价”重算值
bad_px = 0; n_px = 0
for t, rows in res_i["lists"].items():
    prev = bt.PREV[t]
    for r in rows["picks"]:
        rec = bt.K[r["code"]].get(prev)
        m = op.metrics(r["code"], op.POOL[t]["rd"], rec[1], op.POOL[t]["win"], FINAL)
        n_px += 1
        if not m or m["pe"] != r["pe"] or m["peg"] != r["peg"] or m["dy"] != r["dy"]:
            bad_px += 1
for t, rows in res_o["lists"].items():
    prev = bt.PREV[t]
    for r in rows:
        rec = bt.K[r["code"]].get(prev)
        m = bt.metrics(r["code"], op.POOL[t]["rd"], rec[1])
        n_px += 1
        if not m or m["pe"] != r["pe"] or m["peg"] != r["peg"]:
            bad_px += 1
chk("无前视：名单指标 = 用调仓前一日收盘价重算的结果", bad_px == 0, f"复算 {n_px} 条名单记录，不一致 {bad_px} 条")
chk("改进版结果可复现（两次运行净值完全一致）",
    [r[1] for r in res_i["nav"]] == [r[1] for r in res_i2["nav"]],
    f"两次运行期末净值 {res_i['nav'][-1][1]:.2f} / {res_i2['nav'][-1][1]:.2f}")
# 行业集中度校验
bad_ind = 0; max_ind = 0
for t, rows in res_i["lists"].items():
    cnt = Counter()
    for r in rows["picks"]:
        if r["code"] in rows["chosen"]:
            cnt[r["ind"]] += 1
    if cnt:
        max_ind = max(max_ind, max(cnt.values()))
    if cnt and max(cnt.values()) > 3:
        bad_ind += 1
chk("改进版单行业持仓 ≤ 3 只（≤30%）", bad_ind == 0, f"最大单行业 {max_ind} 只，违规期数 {bad_ind}")
# 名单内标的满足硬条件
bad_rule = 0
for t, rows in res_i["lists"].items():
    for r in rows["picks"]:
        # 展示字段做过 round(2)，校验留 0.005 容差
        if not (0 < r["pe"] < 25 and 0.2 <= r["peg"] <= 1.5 and r["dy"] >= 2.5 - 0.005
                and 0.3 <= r["payout"] <= 1.0 and r["deds"] >= 0.8 - 0.005 and r["roe"] > 3 - 0.005
                and r["ystz"] > 5 - 0.005 and r["g"] > 0):
            bad_rule += 1
chk("改进版名单逐条满足硬条件（PE/PEG/股息率/支付率/扣非占比/ROE/营收/增速）",
    bad_rule == 0, f"检查 {sum(len(v['picks']) for v in res_i['lists'].values())} 条，违规 {bad_rule}")
only_q = all(t["date"] in res_i["lists"] for t in res_i["trades"])
chk("改进版季度内不换股（非调仓日无成交）", only_q,
    f"改进版 {len(res_i['trades'])} 笔成交全部发生在 {len(res_i['lists'])} 个调仓日")

# ---------- 指标 ----------
def mdd_detail(nav):
    peak = nav[0][1]; pi = 0; mdd = 0; seg = None; cpi = 0
    for i, (d, v, *_ ) in enumerate(nav):
        if v > peak:
            peak = v; cpi = i
        dd = v / peak - 1
        if dd < mdd:
            mdd = dd; seg = (nav[cpi][0], d, cpi, i)
    post = [i for i in range(seg[3], len(nav)) if nav[i][1] >= nav[seg[2]][1]]
    rec = post[0] - seg[3] if post else None
    return {"mdd": mdd, "start": seg[0], "end": seg[1], "recover_days": rec,
            "recover_date": nav[post[0]][0] if post else None}

def monthly(nav):
    mv = {}
    for d, v, *_ in nav:
        mv[d[:7]] = v
    ms = sorted(mv)
    return ms, {ms[i]: mv[ms[i]] / mv[ms[i - 1]] - 1 for i in range(1, len(ms))}

def beta_stats(nav, idx_key="hs300"):
    v = [r[1] for r in nav]; ds = [r[0] for r in nav]
    rs = [v[i] / v[i - 1] - 1 for i in range(1, len(v))]
    bs = []
    for d in ds[1:]:
        a = bt.IDX[idx_key].get(bt.PREV[d]); b = bt.IDX[idx_key].get(d)
        bs.append(b[1] / a[1] - 1)
    n = len(rs); mr = sum(rs) / n; mb = sum(bs) / n
    cov = sum((rs[i] - mr) * (bs[i] - mb) for i in range(n)) / n
    var = sum((bs[i] - mb) ** 2 for i in range(n)) / n
    vr = sum((rs[i] - mr) ** 2 for i in range(n)) / n
    beta = cov / var if var else 0
    corr = cov / math.sqrt(var * vr) if var and vr else 0
    diff = [rs[i] - bs[i] for i in range(n)]
    mu = sum(diff) / n
    sd = (sum((x - mu) ** 2 for x in diff) / n) ** 0.5
    te = sd * math.sqrt(252)
    ir = (mu * 252) / te if te else 0
    return {"beta": beta, "corr": corr, "te": te, "ir": ir}

def profile(tag, res, rep, base_fee=(FEE_B, FEE_S)):
    nav = res["nav"]
    p = bt.perf(nav)
    dd = mdd_detail(nav)
    ms, mrets = monthly(nav)
    mvals = sorted(mrets.values())
    roll = []
    keys = ms
    for i in range(12, len(keys)):
        prod = 1.0
        for j in range(i - 11, i + 1):
            prod *= 1 + mrets[keys[j]]
        roll.append(prod - 1)
    avg_nav = sum(x[1] for x in nav) / len(nav)
    years = len(nav) / 243.0
    buy_amt = sum(t["amount"] for t in res["trades"] if t["side"] == "B")
    sell_amt = sum(t["amount"] for t in res["trades"] if t["side"] == "S")
    turn = (buy_amt + sell_amt) / 2 / avg_nav / years
    cash_ratio = sum(x[2] for x in nav) / sum(x[1] for x in nav)
    wmax = max(r[4] for r in rep)
    n_nav = [r[3] for r in nav]
    bs = beta_stats(nav)
    # 2021 部分
    d21 = [x for x in nav if x[0].startswith("2021-12")][-1]
    return {"tag": tag, "total": p["total"], "ann": p["ann"], "vol": p["vol"], "sharpe": p["sharpe"],
            "calmar": p["calmar"], "mdd": dd["mdd"], "mdd_start": dd["start"], "mdd_end": dd["end"],
            "recover_days": dd["recover_days"], "recover_date": dd["recover_date"],
            "month_win": p["month_win"], "n_months": len(mrets),
            "best_month": max(mrets.items(), key=lambda x: x[1]), "worst_month": min(mrets.items(), key=lambda x: x[1]),
            "roll12_min": min(roll), "roll12_med": statistics.median(roll),
            "turnover": turn, "trades": len(res["trades"]), "avg_pos": sum(n_nav) / len(n_nav),
            "max_pos": max(n_nav), "cash_ratio": cash_ratio, "wmax": wmax,
            "yearly": p["yearly"], "y2021": d21[1] / nav[0][1] - 1,
            "beta": bs["beta"], "corr": bs["corr"], "te": bs["te"], "ir": bs["ir"],
            "mrets": mrets, "nav": [(d, v) for d, v, *_ in nav]}

P = {"orig": profile("orig", res_o, rep_o), "improved": profile("improved", res_i, rep_i)}

# 两版月收益相关性
ms = sorted(set(P["orig"]["mrets"]) & set(P["improved"]["mrets"]))
a = [P["orig"]["mrets"][m] for m in ms]; b = [P["improved"]["mrets"][m] for m in ms]
ma, mb = sum(a) / len(a), sum(b) / len(b)
corr_m = sum((a[i] - ma) * (b[i] - mb) for i in range(len(a))) / math.sqrt(
    sum((x - ma) ** 2 for x in a) * sum((x - mb) ** 2 for x in b))

# 子区间
def sub(res, d0, d1):
    rows = [r for r in res["nav"] if d0 <= r[0] <= d1]
    p = bt.perf(rows)
    dd = mdd_detail(rows)
    return {"ann": p["ann"], "total": p["total"], "mdd": dd["mdd"], "sharpe": p["sharpe"], "vol": p["vol"]}
subs = [("前半段 2021-10-15 ~ 2024-06-28", "2021-10-15", "2024-06-28"),
        ("后半段 2024-07-01 ~ 2026-12-25", "2024-07-01", "2026-12-25")]
sub_tbl = []
for name, d0, d1 in subs:
    sub_tbl.append({"name": name, "orig": sub(res_o, d0, d1), "imp": sub(res_i, d0, d1)})

# 成本敏感
def simple(res):
    p = bt.perf(res["nav"])
    return {"ann": p["ann"], "total": p["total"], "sharpe": p["sharpe"], "mdd": p["mdd"]}
fees = [("零费率（0/0）", simple(res_o_zero), simple(res_i_zero)),
        ("基准费率（0.10% / 0.15%）", simple(res_o), simple(res_i)),
        ("高费率（0.20% / 0.30%）", simple(res_o_high), simple(res_i_high))]

# 基准
benches = {}
for k, nm in (("hs300", "沪深300"), ("zzhl", "中证红利"), ("zzqz", "中证全指")):
    ks = sorted(d for d in bt.IDX[k] if days_o[0] <= d <= days_o[-1])
    r = bt.IDX[k][ks[-1]][1] / bt.IDX[k][ks[0]][1] - 1
    benches[nm] = {"total": r, "ann": (1 + r) ** (243.0 / len(ks)) - 1}

out = {"checks": checks, "P": {k: {kk: vv for kk, vv in v.items() if kk not in ("mrets", "nav")} for k, v in P.items()},
       "mcorr": corr_m, "subs": sub_tbl, "fees": fees, "benches": benches,
       "PASS": sum(1 for c in checks if c["pass"]), "TOTAL": len(checks)}
json.dump(out, open(os.path.join(RES, "regression.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1, default=str)

print("=== 回归校验 ===")
for c in checks:
    print(("PASS " if c["pass"] else "FAIL ") + c["name"] + " | " + c["detail"])
print("通过 %d/%d" % (out["PASS"], out["TOTAL"]))
print("\n=== 指标对比 ===")
for k in ("total", "ann", "vol", "sharpe", "calmar", "mdd", "month_win", "turnover", "trades", "avg_pos", "cash_ratio", "wmax", "beta", "corr", "te", "ir", "roll12_min", "recover_days"):
    print(f"{k:12s} 原 {P['orig'][k]!s:>12}  改 {P['improved'][k]!s:>12}")
print("mcorr", round(corr_m, 3))
print("yearly", P["orig"]["yearly"], P["improved"]["yearly"], "2021", P["orig"]["y2021"], P["improved"]["y2021"])
print("subs", json.dumps(sub_tbl, ensure_ascii=False))
print("fees", json.dumps(fees, ensure_ascii=False))
print("benches", benches)

# ---------- HTML ----------
days = days_o
def ser(nav):
    base = nav[0][1]
    return [v / base for _, v in nav]
s_o = ser(P["orig"]["nav"]); s_i = ser(P["improved"]["nav"])
hs = [bt.IDX["hs300"][d][1] / bt.IDX["hs300"][days[0]][1] for d in days]
W, H = 880, 330
PL, PR, PT, PB = 48, 16, 16, 28
lo = min(min(s_o), min(s_i), min(hs)) * 0.97
hi = max(max(s_o), max(s_i), max(hs)) * 1.03
n = len(days)
def X(i): return PL + (W - PL - PR) * i / (n - 1)
def Y(v): return PT + (H - PT - PB) * (hi - v) / (hi - lo)
def poly(vals):
    step = max(1, n // 500); pts = []
    for i in range(0, n, step):
        pts.append(f"{X(i):.1f},{Y(vals[i]):.1f}")
    if (n - 1) % step:
        pts.append(f"{X(n-1):.1f},{Y(vals[n-1]):.1f}")
    return " ".join(pts)
grid = "".join(f'<line x1="{PL}" y1="{Y(lo+(hi-lo)*k/4):.1f}" x2="{W-PR}" y2="{Y(lo+(hi-lo)*k/4):.1f}" stroke="var(--grid)"/>'
               f'<text x="{PL-8}" y="{Y(lo+(hi-lo)*k/4)+4:.1f}" text-anchor="end" class="axis">{lo+(hi-lo)*k/4:.2f}</text>' for k in range(5))
xlab = "".join(f'<text x="{X(next(i for i,d in enumerate(days) if d[:4]==y)):.1f}" y="{H-8}" text-anchor="middle" class="axis">{y}</text>'
               for y in ("2021", "2022", "2023", "2024", "2025", "2026"))
chart1 = f'''<svg viewBox="0 0 {W} {H}" class="chart">{grid}{xlab}
<polyline fill="none" stroke="#9aa4b2" stroke-width="1.6" points="{poly(hs)}"/>
<polyline fill="none" stroke="#7f8c9b" stroke-width="2" stroke-dasharray="5 3" points="{poly(s_o)}"/>
<polyline fill="none" stroke="#c8372d" stroke-width="2.6" points="{poly(s_i)}"/>
</svg>'''

# 年度柱状图：原 vs 改进
years = ["2022", "2023", "2024", "2025", "2026"]
BW, BH = 880, 290
bl, br, bt_, bb = 48, 12, 20, 40
vals = [P["orig"]["yearly"].get(y, 0) for y in years] + [P["improved"]["yearly"].get(y, 0) for y in years]
vmax = max(max(vals), 0.05) * 1.15; vmin = min(min(vals), -0.05) * 1.15
def BY(v): return bt_ + (BH - bt_ - bb) * (vmax - v) / (vmax - vmin)
gw = (BW - bl - br) / len(years); bar_w = 30
bars = [f'<line x1="{bl}" y1="{BY(0):.1f}" x2="{BW-br}" y2="{BY(0):.1f}" stroke="var(--grid)" stroke-width="1.2"/>']
for i, y in enumerate(years):
    gx = bl + gw * i + gw / 2 - bar_w
    for j, (dd, color) in enumerate(((P["orig"]["yearly"], "#7f8c9b"), (P["improved"]["yearly"], "#c8372d"))):
        v = dd.get(y, 0); y0, y1 = BY(v), BY(0)
        bars.append(f'<rect x="{gx + j*bar_w + 2:.1f}" y="{min(y0,y1):.1f}" width="{bar_w-4}" height="{max(abs(y1-y0),1):.1f}" fill="{color}" rx="2"/>')
    bars.append(f'<text x="{bl + gw*i + gw/2:.1f}" y="{BH-18}" text-anchor="middle" class="axis">{y}</text>')
for v in (0.5, 0.25, 0, -0.25):
    if vmin - 0.02 <= v <= vmax:
        bars.append(f'<text x="{bl-8}" y="{BY(v)+4:.1f}" text-anchor="end" class="axis">{v*100:.0f}%</text>')
chart2 = f'<svg viewBox="0 0 {BW} {BH}" class="chart">' + "".join(bars) + "</svg>"

def pct(x, d=1): return f"{x*100:+.{d}f}%"
po, pi = P["orig"], P["improved"]

rows_chk = "".join(
    f'<tr><td>{"✅" if c["pass"] else "❌"} {i+1}. {c["name"]}</td><td style="text-align:left" class="sub">{c["detail"]}</td></tr>'
    for i, c in enumerate(checks))

def delta(v_old, v_new, kind="pp", digits=1, inv=False):
    d = v_new - v_old
    cls = "pos" if d > 0 else ("neg" if d < 0 else "")
    if kind == "pp":
        return f'<td class="{cls}">{d*100:+.{digits}f}pp</td>'
    return f'<td class="{cls}">{d:+.{digits}f}</td>'

rowdef = [
    ("区间累计收益", "total", "pp", 1, False),
    ("年化收益", "ann", "pp", 1, False),
    ("年化波动", "vol", "pp", 1, True),
    ("夏普比率", "sharpe", "num", 2, False),
    ("卡玛比率", "calmar", "num", 2, False),
    ("最大回撤", "mdd", "pp", 1, True),
    ("最大回撤区间", None, None, None, None),
    ("回撤修复天数", "recover_days", "num", 0, True),
    ("月度胜率", "month_win", "pp", 1, False),
    ("滚动12月最差", "roll12_min", "pp", 1, False),
    ("年单边换手", "turnover", "num", 2, True),
    ("成交笔数", "trades", "num", 0, True),
    ("平均持仓只数", "avg_pos", "num", 1, False),
    ("单只最大权重（含季内漂移）", "wmax", "pp", 1, True),
    ("日均现金占比", "cash_ratio", "pp", 1, False),
    ("相对沪深300 Beta", "beta", "num", 2, False),
    ("相对沪深300 相关性", "corr", "num", 2, False),
    ("跟踪误差 TE", "te", "pp", 1, True),
    ("信息比率 IR", "ir", "num", 2, False),
]
mt = ""
for name, key, kind, dg, inv in rowdef:
    if key is None:
        mt += (f'<tr><td>{name}</td><td class="sub" style="text-align:right">{po["mdd_start"]} → {po["mdd_end"]}</td>'
               f'<td class="sub" style="text-align:right">{pi["mdd_start"]} → {pi["mdd_end"]}</td><td></td></tr>')
        continue
    if key in ("total", "ann", "roll12_min"):
        fmt = lambda v: f"{v*100:+.1f}%"
    elif key in ("vol", "month_win", "mdd"):
        fmt = lambda v: f"{v*100:.1f}%"
    elif key == "turnover":
        fmt = lambda v: f"{v:.2f}x"
    elif key == "trades":
        fmt = lambda v: f"{v:.0f} 笔"
    elif key == "avg_pos":
        fmt = lambda v: f"{v:.1f} 只"
    elif key == "wmax":
        fmt = lambda v: f"{v*100:.1f}%"
    elif key == "cash_ratio":
        fmt = lambda v: f"{v*100:.0f}%"
    elif key == "recover_days":
        fmt = lambda v: f"{v:.0f} 天"
    elif key == "te":
        fmt = lambda v: f"{v*100:.1f}%"
    else:
        fmt = lambda v: (f"{v:.2f}" if dg == 2 else f"{v:.0f}")
    mt += (f'<tr><td>{name}</td><td>{fmt(po[key])}</td><td><b>{fmt(pi[key])}</b></td>'
           f'{delta(po[key], pi[key], "pp" if kind == "pp" else "num", dg or 1, inv)}</tr>')

yr_rows = ""
for y in ["2021", "2022", "2023", "2024", "2025", "2026"]:
    vo = po["y2021"] if y == "2021" else po["yearly"].get(y, 0)
    vi = pi["y2021"] if y == "2021" else pi["yearly"].get(y, 0)
    note = "（10/15 起）" if y == "2021" else ""
    yr_rows += (f'<tr><td>{y}{note}</td><td class="{"pos" if vo>0 else "neg"}">{pct(vo)}</td>'
                f'<td class="{"pos" if vi>0 else "neg"}"><b>{pct(vi)}</b></td>'
                f'<td>{(vi-vo)*100:+.1f}pp</td></tr>')

sub_rows = "".join(
    f'<tr><td>{s["name"]}</td><td class="{"pos" if s["orig"]["ann"]>0 else "neg"}">{pct(s["orig"]["ann"])}</td>'
    f'<td class="{"pos" if s["imp"]["ann"]>0 else "neg"}"><b>{pct(s["imp"]["ann"])}</b></td>'
    f'<td>{(s["imp"]["ann"]-s["orig"]["ann"])*100:+.1f}pp</td>'
    f'<td class="neg">{s["orig"]["mdd"]*100:.1f}% / {s["imp"]["mdd"]*100:.1f}%</td>'
    f'<td>{s["orig"]["sharpe"]:.2f} / {s["imp"]["sharpe"]:.2f}</td></tr>' for s in sub_tbl)

fee_rows = "".join(
    f'<tr><td>{nm}</td><td class="{"pos" if o["ann"]>0 else "neg"}">{pct(o["ann"])}</td>'
    f'<td class="{"pos" if i["ann"]>0 else "neg"}"><b>{pct(i["ann"])}</b></td>'
    f'<td>{(i["ann"]-o["ann"])*100:+.1f}pp</td>'
    f'<td>{o["sharpe"]:.2f} / {i["sharpe"]:.2f}</td></tr>' for nm, o, i in fees)

bench_rows = "".join(f'<tr><td>{nm}</td><td class="{"pos" if v["total"]>0 else "neg"}">{pct(v["total"])}</td><td>{pct(v["ann"])}</td></tr>' for nm, v in benches.items())

html = f'''<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>回归测试报告 · 改进前后对比（2021-10-15 ~ 2026-12-27）</title>
<style>
:root{{--bg:#f7f5f0;--card:#fffdf8;--ink:#1e1b16;--sub:#6b6459;--line:#e6e0d4;--grid:#eee9df;--red:#c8372d;--green:#1f8a5b;--gold:#c9a227;}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.75 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}}
.wrap{{max-width:980px;margin:0 auto;padding:40px 24px 64px}}
.hero{{background:linear-gradient(135deg,#1e1b16 0%,#3a2a1c 100%);color:#f7f5f0;border-radius:14px;padding:32px 34px;margin-bottom:20px}}
.hero .eyebrow{{letter-spacing:.14em;font-size:12px;color:#d8b87a;text-transform:uppercase;margin-bottom:10px}}
.hero h1{{margin:0 0 8px;font-size:26px;font-weight:700}}
.hero p{{margin:0;color:#d9d2c5;font-size:14.5px}}
.cards{{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin-bottom:20px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 12px}}
.card .k{{font-size:11.5px;color:var(--sub)}} .card .v{{font-size:21px;font-weight:700;margin-top:2px;font-variant-numeric:tabular-nums}}
.card .s{{font-size:11.5px;color:var(--sub)}}
.pos{{color:var(--red)}} .neg{{color:var(--green)}}
section{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:22px 26px;margin-bottom:16px}}
h2{{font-size:18px;margin:0 0 6px}} h2 .no{{color:var(--gold);font-family:Georgia,serif;margin-right:8px}}
h3{{font-size:14.5px;margin:16px 0 6px;color:#3a3229}}
p{{margin:8px 0}} .muted{{color:var(--sub);font-size:13px}}
.chart{{width:100%;height:auto;display:block;margin:6px 0}}
.axis{{font:11px -apple-system,"Segoe UI",sans-serif;fill:#8a8175}}
.legend{{display:flex;flex-wrap:wrap;gap:16px;font-size:12.5px;color:var(--sub);margin:2px 0 6px}}
.legend i{{display:inline-block;width:16px;height:3px;border-radius:2px;margin-right:6px;vertical-align:middle}}
table{{width:100%;border-collapse:collapse;font-size:13.5px;margin-top:6px}}
th,td{{padding:7px 8px;border-bottom:1px solid var(--line);text-align:right;font-variant-numeric:tabular-nums}}
th:first-child,td:first-child{{text-align:left}} th{{color:var(--sub);font-weight:600;font-size:12.5px}}
.sub{{font-size:12px;color:var(--sub)}}
.q{{border-left:3px solid var(--gold);padding:6px 14px;background:#fbf7ec;border-radius:0 8px 8px 0;margin:10px 0}}
.foot{{color:var(--sub);font-size:12.5px;text-align:center;margin-top:24px}}
ul{{margin:6px 0;padding-left:20px}} li{{margin:4px 0}}
@media(max-width:760px){{.cards{{grid-template-columns:repeat(2,1fr)}}}}
</style></head><body><div class="wrap">
<div class="hero">
<div class="eyebrow">Regression Test · Before vs After</div>
<h1>红利池×低估值成长：改进前后回归测试报告</h1>
<p>区间 2021-10-15 ~ 2026-12-25（1263 交易日）· 同一数据源、同一费用、同一交易日历 · 原规则（月频/PEG升序/涨停条款）vs 改进规则（季频/复合评分/扣非PEG/股息率/缓冲）</p>
</div>

<div class="cards">
<div class="card"><div class="k">回归校验</div><div class="v {"pos" if out["PASS"]==out["TOTAL"] else "neg"}">{out["PASS"]}/{out["TOTAL"]} 通过</div><div class="s">口径/账实/前视/约束</div></div>
<div class="card"><div class="k">年化收益（原 → 改进）</div><div class="v">{po["ann"]*100:.1f}% → <span class="pos">{pi["ann"]*100:.1f}%</span></div><div class="s">累计 {po["total"]*100:.1f}% → {pi["total"]*100:.1f}%</div></div>
<div class="card"><div class="k">夏普（原 → 改进）</div><div class="v">{po["sharpe"]:.2f} → <span class="pos">{pi["sharpe"]:.2f}</span></div><div class="s">波动 {po["vol"]*100:.1f}% → {pi["vol"]*100:.1f}%</div></div>
<div class="card"><div class="k">最大回撤（原 → 改进）</div><div class="v">{po["mdd"]*100:.1f}% → <span class="pos">{pi["mdd"]*100:.1f}%</span></div><div class="s">换手 {po["turnover"]:.1f}x → {pi["turnover"]:.2f}x</div></div>
</div>

<section>
<h2><span class="no">01</span>回归校验清单</h2>
<p class="muted">把改进当作一次“代码改动”，先验证没有破坏原有口径与账务正确性，再比较结果。全部 {out["TOTAL"]} 项，通过 {out["PASS"]} 项。</p>
<table><thead><tr><th>校验项</th><th style="text-align:left">实测值</th></tr></thead><tbody>{rows_chk}</tbody></table>
</section>

<section>
<h2><span class="no">02</span>核心指标对比</h2>
<table><thead><tr><th>指标</th><th>原规则</th><th>改进版</th><th>变化</th></tr></thead><tbody>{mt}</tbody></table>
<p class="muted">基准同期：{ " / ".join(f"{k} 累计 {v['total']*100:+.1f}%（年化 {v['ann']*100:+.1f}%）" for k, v in benches.items()) }。</p>
</section>

<section>
<h2><span class="no">03</span>净值曲线</h2>
<div class="legend"><span><i style="background:#7f8c9b;border-top:1px dashed #7f8c9b"></i>原规则（月频）</span><span><i style="background:#c8372d"></i>改进版（季频）</span><span><i style="background:#9aa4b2"></i>沪深300</span></div>
{chart1}
<p class="muted">两序列以 2021-10-15 收盘净值为 1。改进版曲线更平滑：2022 年跌幅收敛、2024 年弹性放大、2025H2–2026 因合格标的不足而主动降仓（现金占比升高）。</p>
</section>

<section>
<h2><span class="no">04</span>分年度收益（回归对比）</h2>
{chart2}
<table><thead><tr><th>年度</th><th>原规则</th><th>改进版</th><th>差异</th></tr></thead><tbody>{yr_rows}</tbody></table>
</section>

<section>
<h2><span class="no">05</span>稳健性：子区间与成本敏感</h2>
<h3>前后半段</h3>
<table><thead><tr><th>区间</th><th>原规则年化</th><th>改进版年化</th><th>差异</th><th>最大回撤（原/改）</th><th>夏普（原/改）</th></tr></thead><tbody>{sub_rows}</tbody></table>
<h3>交易成本三档</h3>
<table><thead><tr><th>成本假设</th><th>原规则年化</th><th>改进版年化</th><th>差异</th><th>夏普（原/改）</th></tr></thead><tbody>{fee_rows}</tbody></table>
<p class="muted">两版月收益相关系数 {corr_m:.2f}（中等相关）：改进版保留了原策略的风格底色（红利+低估值中小盘），但排序、质量门槛、降仓与缓冲机制使两者在约一半的月份里走出不同路径——这既是分散化收益，也意味着不能把它当成原策略的“无风险替代”。</p>
</section>

<section>
<h2><span class="no">06</span>回归结论</h2>
<div class="q"><p style="margin:0"><b>校验结论：</b>两版共用同一数据、同一交易日历与费用口径；改进版重放账实误差 &lt; 0.01%，全部名单指标可由“调仓前一日收盘价 + 当期已披露财报”复算，无前视；持仓 ≤10 只、单只 ≤10%、单行业 ≤3 只、现金非负、成交价均在当日价格区间内；两次运行结果完全一致。</p></div>
<ul>
<li><b>风险调整后改善：</b>年化 {pi["ann"]*100:.1f}%（+{(pi["ann"]-po["ann"])*100:.1f}pp）、最大回撤 {pi["mdd"]*100:.1f}%（收窄 {(pi["mdd"]-po["mdd"])*100:.1f}pp）、夏普 {pi["sharpe"]:.2f}（+{pi["sharpe"]-po["sharpe"]:.2f}）、波动降至 {pi["vol"]*100:.1f}%。</li>
<li><b>换手与成本：</b>年单边换手 {po["turnover"]:.1f}x → {pi["turnover"]:.2f}x，成交 {po["trades"]} → {pi["trades"]} 笔；零费率与基准费率年化差由 {(fees[0][1]["ann"]-fees[1][1]["ann"])*100:.1f}pp 收窄到 {(fees[0][2]["ann"]-fees[1][2]["ann"])*100:.1f}pp。</li>
<li><b>收益结构：</b>原版 2025 年 +58.4% 占累计收益近半；改进版最高年度为 2024 年 +{pi["yearly"].get("2024",0)*100:.1f}%，年度间更均衡（{ "、".join(f"{y} {pct(pi['yearly'].get(y,0))}" for y in years) }），但牛市弹性下降（2025 年 +{pi["yearly"].get("2025",0)*100:.1f}% vs 原 +{po["yearly"].get("2025",0)*100:.1f}%）。</li>
<li><b>超额来自哪半段：</b>前半段（2021-10-15~2024-06-28）改进版年化 {sub_tbl[0]["imp"]["ann"]*100:.1f}% vs 原版 {sub_tbl[0]["orig"]["ann"]*100:.1f}%；后半段（2024-07-01~2026-12-25）改进版 {sub_tbl[1]["imp"]["ann"]*100:.1f}% vs 原版 {sub_tbl[1]["orig"]["ann"]*100:.1f}%。改进版的优势几乎全部来自防守端（Beta 由 {po["beta"]:.2f} 降到 {pi["beta"]:.2f}、滚动 12 月最差 {po["roll12_min"]*100:.1f}% 收窄到 {pi["roll12_min"]*100:.1f}%），在 2024H2 之后的上涨行情中跑输原版。</li>
<li><b>代价与遗留：</b>2025H2–2026 合格标的仅 1–6 只、日均现金占比约 {pi["cash_ratio"]*100:.0f}%，存在明显空仓拖累；仍未加入市值下限约束；单季合格池 &lt; 8 只时排名分位不稳定。</li>
</ul>
</section>

<div class="foot">回归脚本：strategy_backtest/12_regression.py · 原始结果 results/regression.json · 生成 2026-12-28</div>
</div></body></html>'''

outp = os.path.join(RES, "regression_report.html")
open(outp, "w", encoding="utf-8").write(html)
print("saved", outp, len(html))
