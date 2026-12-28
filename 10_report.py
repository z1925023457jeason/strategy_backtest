# -*- coding: utf-8 -*-
"""阶段10：生成 HTML 分析报告"""
import json, os, importlib.util

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
D = json.load(open(os.path.join(RES, "report_data.json"), encoding="utf-8"))
NAV = json.load(open(os.path.join(RES, "nav_series.json"), encoding="utf-8"))
POOL = json.load(open(os.path.join(RES, "pool_benchmark.json"), encoding="utf-8"))
spec = importlib.util.spec_from_file_location("bt", os.path.join(HERE, "06_backtest.py"))
bt = importlib.util.module_from_spec(spec); spec.loader.exec_module(bt)

# ---------- 图表数据 ----------
START = "2021-10-15"
days = [d for d in bt.CAL if d >= START and d <= "2026-12-25"]

def idx_series(key):
    base = bt.IDX[key][days[0]][1]
    return [bt.IDX[key][d][1] / base for d in days]

strategy = [v for d, v in NAV]
base_s = NAV[0][1]
strategy = [v / base_s for v in strategy]
hs300 = idx_series("hs300")
zzhl = idx_series("zzhl")
zzqz = idx_series("zzqz")
# 红利池等权（月度）
import bisect
day_idx = {d: i for i, d in enumerate(days)}
pool_pts = []
for d, v, k in POOL:
    i = day_idx.get(d)
    if i is None:
        j = bisect.bisect_left(days, d)
        if j < len(days):
            i = j
    if i is not None:
        pool_pts.append((i, v))

W, H = 880, 330
PAD_L, PAD_R, PAD_T, PAD_B = 48, 16, 16, 28
lo = min(min(strategy), min(hs300), min(zzhl), min(zzqz), min(v for _, v in pool_pts)) * 0.98
hi = max(max(strategy), max(hs300), max(zzhl), max(zzqz), max(v for _, v in pool_pts)) * 1.02
n = len(days)

def X(i): return PAD_L + (W - PAD_L - PAD_R) * i / (n - 1)
def Y(v): return PAD_T + (H - PAD_T - PAD_B) * (hi - v) / (hi - lo)

def poly(vals):
    step = max(1, n // 500)
    pts = []
    for i in range(0, n, step):
        pts.append(f"{X(i):.1f},{Y(vals[i]):.1f}")
    if (n - 1) % step != 0:
        pts.append(f"{X(n-1):.1f},{Y(vals[n-1]):.1f}")
    return " ".join(pts)

# 网格与刻度
yticks = []
for k in range(5):
    v = lo + (hi - lo) * k / 4
    yticks.append((Y(v), f"{v:.2f}"))
xticks = []
for y in ("2021", "2022", "2023", "2024", "2025", "2026"):
    for i, d in enumerate(days):
        if d[:4] == y and (not xticks or xticks[-1][1] != y):
            xticks.append((X(i), y))
            break

grid = "".join(f'<line x1="{PAD_L}" y1="{y:.1f}" x2="{W-PAD_R}" y2="{y:.1f}" stroke="var(--grid)" stroke-width="1"/>'
               f'<text x="{PAD_L-8}" y="{y+4:.1f}" text-anchor="end" class="axis">{lab}</text>' for y, lab in yticks)
xlab = "".join(f'<text x="{x:.1f}" y="{H-8}" text-anchor="middle" class="axis">{y}</text>' for x, y in xticks)

poolpoly = " ".join(f"{X(i):.1f},{Y(v):.1f}" for i, v in pool_pts)
chart1 = f'''<svg viewBox="0 0 {W} {H}" class="chart" role="img" aria-label="净值曲线">
{grid}{xlab}
<polyline fill="none" stroke="#9aa4b2" stroke-width="1.6" points="{poly(hs300)}"/>
<polyline fill="none" stroke="#c9a227" stroke-width="1.8" points="{poly(zzhl)}"/>
<polyline fill="none" stroke="#7d5ba6" stroke-width="1.4" points="{poly(zzqz)}"/>
<polyline fill="none" stroke="#e08a3c" stroke-width="1.8" points="{poolpoly}"/>
<polyline fill="none" stroke="#c8372d" stroke-width="2.4" points="{poly(strategy)}"/>
</svg>'''

# ---------- 年度柱状图 ----------
years = ["2022", "2023", "2024", "2025", "2026"]
S = D["strategy_yearly"]; P = D["pool_yearly"]; H3 = D["hs300_yearly"]; HL = D["zzhl_yearly"]; QZ = D["zzqz_yearly"]
groups = [("策略", S, "#c8372d"), ("红利池等权", P, "#e08a3c"), ("沪深300", H3, "#7f8c9b"), ("中证红利", HL, "#c9a227"), ("中证全指", QZ, "#7d5ba6")]
BW, BH = 880, 300
bp_l, bp_r, bp_t, bp_b = 48, 12, 20, 44
allv = [S.get(y, 0) for y in years] + [P.get(y, 0) for y in years] + [H3.get(y, 0) for y in years] + [HL.get(y, 0) for y in years] + [QZ.get(y, 0) for y in years]
vmax = max(max(allv), 0.05) * 1.15
vmin = min(min(allv), -0.05) * 1.15
def BY(v): return bp_t + (BH - bp_t - bp_b) * (vmax - v) / (vmax - vmin)
bar_w = 22
gw = (BW - bp_l - bp_r) / len(years)
bars = []
zero = BY(0)
bars.append(f'<line x1="{bp_l}" y1="{zero:.1f}" x2="{BW-bp_r}" y2="{zero:.1f}" stroke="var(--grid)" stroke-width="1.2"/>')
for i, y in enumerate(years):
    gx = bp_l + gw * i + gw / 2 - bar_w * len(groups) / 2
    for j, (name, dd, color) in enumerate(groups):
        v = dd.get(y, 0)
        y0 = BY(v); y1 = BY(0)
        top = min(y0, y1); h = abs(y1 - y0)
        bars.append(f'<rect x="{gx + j*bar_w:.1f}" y="{top:.1f}" width="{bar_w-3}" height="{max(h,1):.1f}" fill="{color}" rx="2"/>')
    bars.append(f'<text x="{bp_l + gw*i + gw/2:.1f}" y="{BH-22}" text-anchor="middle" class="axis" style="font-size:12px">{y}</text>')
# y ticks
for v in (0.6, 0.3, 0, -0.3):
    bars.append(f'<text x="{bp_l-8}" y="{BY(v)+4:.1f}" text-anchor="end" class="axis">{v*100:.0f}%</text>')
chart2 = f'<svg viewBox="0 0 {BW} {BH}" class="chart" role="img" aria-label="分年度收益">' + "".join(bars) + "</svg>"

# ---------- 表格 ----------
def pct(x, digits=1):
    return f"{x*100:+.{digits}f}%"

rows_year = ""
for y in ["2021", "2022", "2023", "2024", "2025", "2026"]:
    note = "（10/15 起）" if y == "2021" else ""
    rows_year += f"<tr><td>{y}{note}</td>"
    for dd in (S, P, H3, HL, QZ):
        v = dd.get(y)
        if v is None:
            rows_year += "<td>—</td>"
        else:
            cls = "pos" if v > 0 else "neg"
            rows_year += f'<td class="{cls}">{v*100:+.1f}%</td>'
    rows_year += "</tr>"
# 累计行
rows_year += f'<tr class="total"><td>区间累计</td><td class="pos">{D["perf"]["total"]*100:+.1f}%</td><td class="pos">{D["pool_total"]*100:+.1f}%</td><td class="neg">{D["bench"]["hs300_total"]*100:+.1f}%</td><td class="pos">{D["bench"]["zzhl_total"]*100:+.1f}%</td><td class="neg">{D["bench"]["zzqz_total"]*100:+.1f}%</td></tr>'
rows_year += f'<tr><td>年化</td><td class="pos">{D["perf"]["ann"]*100:+.1f}%</td><td class="pos">{D["pool_ann"]*100:+.1f}%</td><td class="neg">{D["bench"]["hs300_ann"]*100:+.1f}%</td><td class="pos">{D["bench"]["zzhl_ann"]*100:+.1f}%</td><td class="neg">{D["bench"]["zzqz_ann"]*100:+.1f}%</td></tr>'

V = {v["tag"]: v for v in D.get("variants", [])}
vrows = [
    ("主策略（PEG 升序取前10）", "main_peg", "基准口径：扣非ROE>3%、营收>5%、净利>11%、0<PE<25、PEG 0.08~1.9"),
    ("排序改：支付率降序", "sort_payout", "通过筛选后按近3年分红率排序（即完全不加 PEG 排序）"),
    ("排序改：扣非ROE 降序", "sort_roe", "通过筛选后按扣非 ROE 排序"),
    ("排序改：PE 升序", "sort_pe", "通过筛选后按 PE 最低排序（最便宜）"),
    ("关闭涨停卖出规则", "no_limit_rule", "去掉“昨日涨停暂不卖 / 开板次日卖”"),
    ("零交易成本", "zero_fee", "佣金、印花税、滑点全部设为 0"),
    ("高交易成本", "high_fee", "买入 0.2% + 卖出 0.3%"),
    ("最多 5 只", "top5", "提高集中度"),
    ("最多 20 只", "top20", "降低集中度"),
    ("不做月度再平衡", "no_reweight", "只换股，不按月把权重拉回等权"),
]
var_rows = ""
for name, tag, desc in vrows:
    v = V.get(tag)
    if not v:
        continue
    var_rows += (f'<tr><td><b>{name}</b><div class="sub">{desc}</div></td>'
                 f'<td>{v["ann"]*100:+.1f}%</td><td>{v["total"]*100:+.1f}%</td>'
                 f'<td class="neg">{v["mdd"]*100:.1f}%</td><td>{v["vol"]*100:.1f}%</td>'
                 f'<td>{v["sharpe"]:.2f}</td><td>{v["turnover_1way"]:.1f}x</td></tr>')

ind = D.get("profile", {}).get("industry", [])[:10]
freq = D.get("profile", {}).get("freq", [])[:12]
ind_max = ind[0][1] if ind else 1
ind_rows = "".join(f'<div class="barrow"><span class="bname">{k}</span><span class="btrack"><span class="bfill" style="width:{v/ind_max*100:.0f}%"></span></span><span class="bval">{v}</span></div>' for k, v in ind)
freq_rows = "".join(f'<span class="chip">{c} <em>{v}期</em></span>' for c, v in freq)

P_D = D["perf"]
alpha_bp = (P_D["ann"] - D["pool_ann"]) * 10000
html = f'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>策略回测分析报告 · 红利+低估值成长（2021-10-15 ~ 2026-12-27）</title>
<style>
:root{{--bg:#f7f5f0;--card:#fffdf8;--ink:#1e1b16;--sub:#6b6459;--line:#e6e0d4;--grid:#eee9df;--red:#c8372d;--green:#1f8a5b;--gold:#c9a227;--purple:#7d5ba6;}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);font:15px/1.75 -apple-system,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;}}
.wrap{{max-width:960px;margin:0 auto;padding:40px 24px 64px;}}
.hero{{background:linear-gradient(135deg,#1e1b16 0%,#3a2a1c 100%);color:#f7f5f0;border-radius:14px;padding:32px 34px;margin-bottom:22px;}}
.hero .eyebrow{{letter-spacing:.14em;font-size:12px;color:#d8b87a;text-transform:uppercase;margin-bottom:10px;}}
.hero h1{{margin:0 0 8px;font-size:27px;line-height:1.35;font-weight:700;}}
.hero p{{margin:0;color:#d9d2c5;font-size:14.5px;}}
.cards{{display:grid;grid-template-columns:repeat(6,1fr);gap:10px;margin-bottom:22px;}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:14px 12px;}}
.card .k{{font-size:11.5px;color:var(--sub);letter-spacing:.02em;}}
.card .v{{font-size:22px;font-weight:700;margin-top:2px;font-variant-numeric:tabular-nums;}}
.card .s{{font-size:11.5px;color:var(--sub);}}
.pos{{color:var(--red)}} .neg{{color:var(--green)}}
section{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:24px 26px;margin-bottom:18px;}}
h2{{font-size:18px;margin:0 0 4px;}} h2 .no{{color:var(--gold);font-family:Georgia,serif;margin-right:8px;}}
h3{{font-size:14.5px;margin:18px 0 8px;color:#3a3229;}}
p{{margin:8px 0;}} .muted{{color:var(--sub);font-size:13px;}}
.chart{{width:100%;height:auto;display:block;margin:8px 0 4px;}}
.axis{{font:11px -apple-system,"Segoe UI",sans-serif;fill:#8a8175;}}
.legend{{display:flex;flex-wrap:wrap;gap:16px;font-size:12.5px;color:var(--sub);margin:2px 0 4px;}}
.legend i{{display:inline-block;width:14px;height:3px;border-radius:2px;margin-right:6px;vertical-align:middle;}}
table{{width:100%;border-collapse:collapse;font-size:13.5px;margin-top:6px;}}
th,td{{padding:8px 8px;border-bottom:1px solid var(--line);text-align:right;font-variant-numeric:tabular-nums;}}
th:first-child,td:first-child{{text-align:left;}}
th{{color:var(--sub);font-weight:600;font-size:12.5px;}}
tr.total td{{font-weight:700;border-top:2px solid var(--ink);}}
.sub{{font-size:12px;color:var(--sub);font-weight:400;}}
ul{{margin:6px 0;padding-left:20px;}} li{{margin:5px 0;}}
.q{{border-left:3px solid var(--gold);padding:6px 14px;background:#fbf7ec;border-radius:0 8px 8px 0;margin:10px 0;}}
.grid2{{display:grid;grid-template-columns:1fr 1fr;gap:22px;}}
.barrow{{display:flex;align-items:center;gap:8px;margin:5px 0;font-size:13px;}}
.bname{{width:82px;color:#4a4238;}} .btrack{{flex:1;height:9px;background:#f0ebe0;border-radius:5px;overflow:hidden;}} .bfill{{display:block;height:100%;background:#c8372d;opacity:.82;border-radius:5px;}} .bval{{width:26px;text-align:right;color:var(--sub);font-variant-numeric:tabular-nums;}}
.chip{{display:inline-block;background:#f4efe4;border:1px solid var(--line);border-radius:16px;padding:4px 12px;margin:4px 6px 0 0;font-size:12.5px;font-variant-numeric:tabular-nums;}} .chip em{{font-style:normal;color:var(--sub);}}
.tag{{display:inline-block;font-size:11.5px;padding:2px 8px;border-radius:4px;background:#f1e7d6;color:#7a5b22;margin-right:4px;}}
.foot{{color:var(--sub);font-size:12.5px;text-align:center;margin-top:26px;}}
@media(max-width:760px){{.cards{{grid-template-columns:repeat(2,1fr);}}.grid2{{grid-template-columns:1fr;}}}}
</style>
</head>
<body>
<div class="wrap">
<div class="hero">
  <div class="eyebrow">Strategy Backtest Review</div>
  <h1>红利池 × 低估值成长：月度轮动策略回测分析</h1>
  <p>回测区间 2021-10-15 ~ 2026-12-27（实际交易日 2021-10-15 ~ 2026-12-25）· 全A 剔除科创板/北交所/ST/停牌/上市未满300天 · 月度调仓 · 等权 10 只</p>
</div>

<div class="cards">
  <div class="card"><div class="k">区间累计收益</div><div class="v pos">+{P_D["total"]*100:.1f}%</div><div class="s">沪深300 -20.9%</div></div>
  <div class="card"><div class="k">年化收益</div><div class="v pos">+{P_D["ann"]*100:.1f}%</div><div class="s">中证红利 +1.6%</div></div>
  <div class="card"><div class="k">最大回撤</div><div class="v neg">{P_D["mdd"]*100:.1f}%</div><div class="s">2023-09-04 → 2024-02-05</div></div>
  <div class="card"><div class="k">夏普比率</div><div class="v">{P_D["sharpe"]:.2f}</div><div class="s">年化波动 {P_D["vol"]*100:.1f}%</div></div>
  <div class="card"><div class="k">月度胜率</div><div class="v">{P_D["month_win"]*100:.0f}%</div><div class="s">62 个月度区间</div></div>
  <div class="card"><div class="k">年单边换手</div><div class="v">{V["main_peg"]["turnover_1way"]:.1f}x</div><div class="s">760 笔成交</div></div>
</div>

<section>
<h2><span class="no">01</span>净值表现</h2>
<div class="legend">
  <span><i style="background:#c8372d"></i>策略</span>
  <span><i style="background:#e08a3c"></i>红利池等权（未筛选）</span>
  <span><i style="background:#7f8c9b"></i>沪深300</span>
  <span><i style="background:#c9a227"></i>中证红利</span>
  <span><i style="background:#7d5ba6"></i>中证全指</span>
</div>
{chart1}
<p class="muted">说明：策略为每日收盘净值（含分红再投资近似、已扣双边交易成本 0.10%/0.15%）；指数为价格指数。所有序列以 2021-10-15 归一化为 1。</p>
</section>

<section>
<h2><span class="no">02</span>分年度收益对比</h2>
{chart2}
<table>
<thead><tr><th>年度</th><th>策略</th><th>红利池等权</th><th>沪深300</th><th>中证红利</th><th>中证全指</th></tr></thead>
<tbody>{rows_year}</tbody>
</table>
<p class="muted">策略相对“红利池等权”的超额并不稳定：2022 年跑输 13.0 个百分点，2025 年跑赢 28.7 个百分点；超额主要集中在 2023、2025 两年。</p>
</section>

<section>
<h2><span class="no">03</span>规则拆解与回测口径（必须先看）</h2>
<p class="muted">策略原文多处未给出可执行定义，以下为本次回测采用的明确口径；结论对这些假设敏感。</p>
<div class="grid2">
<div>
<h3>选股条件</h3>
<ul>
<li><b>近3年分红率前10%</b>：定义为“近3个完整年度累计每股现金分红 ÷ 累计年报EPS”（股利支付率），窗口按法定披露截止日滚动（7 月起滚动到上一年度）。全市场约 4,400 只有效标的中取前 10%（约 340 只）。</li>
<li><b>0 &lt; PE &lt; 25</b>：PE(TTM) = 调仓前一日收盘价 ÷ TTM 每股收益（由累计 EPS 滚动计算）。</li>
<li><b>扣非 ROE &gt; 3%</b>：加权 ROE ×（扣非净利润 ÷ 归母净利润），一/三季报扣非数据用利润表补齐。</li>
<li><b>营收增 &gt; 5%、净利增 &gt; 11%</b>：最近已披露报告期的累计同比（YSTZ / SJLTZ）。</li>
<li><b>PEG 0.08 ~ 1.9</b>：PEG = PE(TTM) ÷ 净利同比（百分点）。</li>
<li><b>取前 10</b>：原文未规定排序，主口径按 PEG 升序；另测 PE、ROE、分红率排序（见第 04 节）。</li>
</ul>
</div>
<div>
<h3>交易与制度</h3>
<ul>
<li><b>调仓时点</b>：每月首个交易日开盘执行，决策只使用前一交易日收盘数据与当时已披露财报（按法定披露截止日）。2021-10-15 为期初建仓日。</li>
<li><b>仓位</b>：等权 1/N 满仓（N 为当期入选数，≤10）；不足 10 只即“空位用现金平均买入”。</li>
<li><b>费用</b>：买入 0.10%、卖出 0.15%（佣金+印花税+滑点近似）。</li>
<li><b>涨停规则</b>：昨日涨停的卖出顺延；持仓“前日涨停、昨日开板”次日开盘卖。</li>
<li><b>不可交易</b>：停牌、开盘涨停无法买入或卖出的顺延处理。</li>
<li><b>数据</b>：东财业绩报表/利润表/分红表（按报告期全市场抓取）+ 腾讯前复权日线。</li>
</ul>
</div>
</div>
</section>

<section>
<h2><span class="no">04</span>收益归因：收益来自哪里</h2>
<table>
<thead><tr><th>变体</th><th>年化</th><th>累计</th><th>最大回撤</th><th>波动</th><th>夏普</th><th>年换手</th></tr></thead>
<tbody>{var_rows}</tbody>
</table>
<h3>拆解</h3>
<ul>
<li><b>红利池本身（等权持有全部前10%候选，月度再平衡、不计费用）：年化 {D["pool_ann"]*100:.1f}%</b>，同期中证红利仅 +1.6%。说明“红利”贡献有限，<b>等权 + 小盘 + 剔除ST/亏损</b> 的风格暴露才是收益主体。</li>
<li><b>筛选条件 + 排序贡献约 {alpha_bp:.0f} 个基点/年</b>（17.0% vs 11.4%），但高度依赖排序方式：PE 升序 26.9% &gt; PEG 17.0% &gt; 支付率 10.8% &gt; ROE 8.4%。<b>“取前10”的排序规则是策略最大的未定义项，也是收益差异的最大来源。</b></li>
<li><b>涨停交易规则贡献约 +2.1pp/年</b>（17.0% vs 14.9%），但只触发 27 次（5.2 年），样本小、稳健性弱。</li>
<li><b>交易成本拖累约 -1.4pp/年</b>（零费率 18.4% vs 主策略 17.0%）；年单边换手 4.6 倍，760 笔成交。</li>
<li><b>集中度</b>：5 只 8.7%、10 只 17.0%、20 只 17.1%（20 只回撤 -25.3%、夏普 0.62，风险调整后更优）。收益对少数股票依赖重，前 3 大盈利贡献分别约 16.3/12.2/10.9 万元（初始资金 100 万）。</li>
</ul>
</section>

<section>
<h2><span class="no">05</span>持仓画像</h2>
<div class="grid2">
<div>
<h3>行业分布（63 期名单累计）</h3>
{ind_rows}
</div>
<div>
<h3>入选组合的平均财务特征</h3>
<div class="q">
PE(TTM) <b>15.4</b> · 扣非ROE <b>8.6%</b> · 营收同比 <b>+35.8%</b> · 净利同比 <b>+85.1%</b> · PEG <b>0.27</b>
</div>
<p class="muted">筛选条件里的营收/净利门槛（5%/11%）远低于实际入选组合的均值：真正起筛选作用的是 <b>PEG 排序</b>与 <b>PE 上限</b>，而 PEG 排序把“净利同比增速最高”的股票推到最前。组合实质是<b>“高分红 + 高增速（多为周期反转/低基数）+ 低 PE”的中小盘价值成长</b>，而不是传统意义上的高股息红利组合。</p>
<h3>高频入选标的</h3>
{freq_rows}
</div>
</div>
</section>

<section>
<h2><span class="no">06</span>策略逻辑审视：问题与风险</h2>
<ol>
<li><b>规则不完整（最大问题）：</b>“取前10”没有排序定义。按 PE 排序年化 26.9%、按 PEG 17.0%、按分红率 10.8%，同一套筛选条件结果差异 18 个百分点/年，说明回测结果不可复现、不可外推。</li>
<li><b>PEG 的口径陷阱：</b>净利增速用单季/累计同比，低基数下会极大（入选均值 85%），PEG 自动落到 0.08~0.3。PEG 下限 0.08 实质没有过滤作用，范围 0.08~1.9 过宽；策略等于“买当期增速最高的股票”，并未检验增速质量与可持续性（扣非占比、现金流、周期位置）。</li>
<li><b>“分红率”口径单一：</b>支付率高的周期股（盈利高点大比例分红、EPS 也高）与真正的高股息（股息率 5%+、业绩稳）是两类资产；缺股息率维度会让组合在周期下行期同时丢盈利和估值。</li>
<li><b>换手过高：</b>月度调仓 + 每月等权再平衡带来 4.6 倍/年单边换手、760 笔交易，1.4pp/年的成本拖累；“不在名单即卖”对名单噪声没有缓冲。</li>
<li><b>交易规则与基本面逻辑自相矛盾：</b>“昨日涨停暂不卖、开板次日卖”是短线情绪规则，与红利低估值的中长期持有逻辑冲突；回测虽贡献 +2pp，但仅 27 次触发，极可能是样本内拟合。</li>
<li><b>波动与回撤：</b>年化波动 26.6%、最大回撤 -29.7%（2023-09 至 2024-02，微盘流动性冲击），与红利策略“低波稳健”的定位严重不符；回撤修复用了 137 个交易日。</li>
<li><b>收益高度集中：</b>2025 年 +58.4% 贡献了累计收益的近一半；2022 年 -8.6% 跑输基准 13pp。策略本质是一个高 beta 的中小盘周期成长组合，对风格切换极度敏感。</li>
<li><b>数据/制度近似：</b>ST 与风险警示用当前状态近似（历史 ST 状态无法精确还原）；停牌股票只在候选池内有 K 线可判断；财务用法定披露截止日，个别延期披露存在轻微前视；ST 股 5% 涨跌幅、主板/创业板阈值做了近似判断。</li>
</ol>
</section>

<section>
<h2><span class="no">07</span>改进建议</h2>
<ul>
<li><b>先把排序固定下来：</b>建议用复合评分（如 PEG 40% + 近3年股息率 30% + 扣非ROE 30%）或直接 PE 升序；无论选哪种都要写入规则并做样本外（2020 前/2027 后）验证。</li>
<li><b>修 PEG：</b>用一致预期增速或 3 年净利复合增速替代单期同比；PEG 下限定为 0 而非 0.08，并用“扣非净利/归母净利”“经营现金流/净利”过滤一次性收益。</li>
<li><b>补“股息率”维度：</b>分红率同时要求近3年股息率 &gt; 2.5%（按调仓前收盘价计算），剔除一次性异常高分红。</li>
<li><b>降低换手：</b>季度调仓或引入名单缓冲（跌出前 15% 才卖）、设置持有期；取消每月强制等权再平衡（no_reweight 变体年换手 4.1x、交易笔数减半，年化仅低 2pp）。</li>
<li><b>去掉与逻辑矛盾的涨停规则</b>，或仅作为独立小仓位策略验证。</li>
<li><b>风险约束：</b>个股上限 15%、单一行业上限 30%；限制微盘暴露（如剔除市值后 20% 分位）；波动率目标或大盘指数对冲。将 10 只扩到 20 只能把回撤从 -29.7% 降到 -25.3%、夏普从 0.56 提到 0.62。</li>
<li><b>基准换为中证红利全收益（H00922）与等权全A（000985 等权替代）</b>，并补上 2018-2021 与 2026 之后的样本外区间。</li>
</ul>
</section>

<section>
<h2><span class="no">08</span>结论</h2>
<div class="q">
<p style="margin:0"><b>回测结论：</b>按本报告口径，策略 2021-10-15 ~ 2026-12-27 累计 <b>+{P_D["total"]*100:.1f}%</b>、年化 <b>+{P_D["ann"]*100:.1f}%</b>，最大回撤 <b>{P_D["mdd"]*100:.1f}%</b>、夏普 <b>{P_D["sharpe"]:.2f}</b>，同期沪深300 年化 -4.6%、中证红利 +1.6%、红利候选池等权 +11.4%。策略显著跑赢基准，但超额的一半来自 2025 年，且对“排序规则”极度敏感。</p>
</div>
<p><b>策略判断：</b>“近3年分红率前10% + 低 PE + 高增速、PEG 合理”的框架在上行周期有效，但当前规则存在三处硬伤——<b>排序未定义、PEG 用单期增速导致选到周期高点的高增速股、月度换手过高</b>。它现在更接近“高股息池里的高增速动量策略”，波动与回撤都超出红利策略应有的量级。建议先按第 07 节固定规则并补股息率/现金流约束，再用 2018-2021 样本外验证；在此之前，不宜把它当作稳健的红利策略配置大仓位。</p>
</section>

<div class="foot">数据来源：东方财富数据中心（业绩报表/利润表/分红送配，按报告期全市场抓取）· 腾讯自选股（前复权日线、指数）<br>回测框架：自建日频事件驱动引擎 · 报告生成 2026-12-28 · 结果文件见 results/ 目录</div>
</div>
</body>
</html>'''

out = os.path.join(RES, "strategy_report.html")
open(out, "w", encoding="utf-8").write(html)
print("saved", out, len(html))
