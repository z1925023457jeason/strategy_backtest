# -*- coding: utf-8 -*-
"""阶段16：季度调仓一键脚本
流程：增量更新财报/分红 → 重算红利候选池 → 增量更新行情 → 选股 → 对比持仓 → 生成买卖计划

用法：
  python run_quarter.py                    # 自动算下一个调仓日；未到决策日则为预演
  python run_quarter.py --date 2027-01-04  # 指定调仓日
  python run_quarter.py --asof 2026-12-31  # 指定决策基准日（用该日收盘价）
  python run_quarter.py --offline          # 不联网，只用本地数据重算
  python run_quarter.py --source ledger    # 持仓与现金取实盘账本快照（工作台生成）
  python run_quarter.py --source backtest  # 持仓与现金取回测账本 improved_trades.csv
  # --source auto（默认）：存在实盘账本快照则用实盘，否则回测
"""
import argparse, csv, datetime, importlib.util, json, math, os, sys, time, urllib.request
from collections import defaultdict, Counter
from concurrent.futures import ThreadPoolExecutor

if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
RES = os.path.join(HERE, "results")
UA = {"User-Agent": "Mozilla/5.0"}

# 改进版最终配置（与 11_opt / 12_regression 一致）
CFG = {
    "N": 10, "buffer": 15, "freq": "Q",
    "weights": {"peg": 0.4, "dy": 0.3, "roe": 0.3},
    "pe_max": 25, "roe_min": 3, "ystz_min": 5, "ded_share_min": 0.8,
    "peg_min": 0.2, "peg_max": 1.5, "g_cap": 100,
    "payout_min": 0.3, "payout_max": 1.0, "dy_min": 2.5,
    "ind_cap": 0.30, "max_single": 0.10,   # 单只上限：默认 10%，可被实盘账本配置 / --max-single 覆盖
    "min_mcap": 0.0,          # 流通市值下限（亿元，0 = 关闭；数据来自 data/mktcap.json）
}

# 流通市值表：{code: {name, price, float_mcap, total_mcap}}，main() 里从 data/mktcap.json 加载
MKT_CAP = {}


def load_mktcap():
    global MKT_CAP
    p = os.path.join(DATA, "mktcap.json")
    try:
        MKT_CAP = (json.load(open(p, encoding="utf-8")).get("data") or {})
    except Exception:
        MKT_CAP = {}
    return MKT_CAP


# ---------------- 日期 ----------------
# 交易日历统一走 trade_cal.py（data/trade_cal.json 上交所官方休市安排，2019+ 可查）
import trade_cal

is_trading_day = trade_cal.is_trading_day
prev_trading_day = trade_cal.prev_trading_day
next_trading_day = trade_cal.next_trading_day


def next_quarter_date(today):
    """下一个季度调仓日：季度首月(1/4/7/10)的第一个交易日"""
    return trade_cal.next_quarter_date(today)


def avail_date(rd):
    """法定披露截止日（PIT 可用日）"""
    y, md = int(rd[:4]), rd[5:]
    if md == "03-31":
        return "%d-04-30" % y
    if md == "06-30":
        return "%d-08-31" % y
    if md == "09-30":
        return "%d-10-31" % y
    if md == "12-31":
        return "%d-04-30" % (y + 1)
    return rd


# ---------------- 网络 ----------------
def get_json(url, timeout=25, retry=3):
    for i in range(retry):
        try:
            req = urllib.request.Request(url, headers=UA)
            return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore"))
        except Exception:
            time.sleep(1.0 + i)
    return None


def fetch_kline(code, start, end):
    sym = ("sh" if code[0] in "69" else "sz") + code
    u = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,%s,%s,640,qfq"
         % (sym, start, end))
    d = get_json(u)
    if not d:
        return None
    try:
        k = d["data"][sym]
        kq = k.get("qfqday") or k.get("day") or []
    except Exception:
        return None
    rows = {}
    for r in kq:
        try:
            rows[r[0]] = [float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])]
        except Exception:
            pass
    return rows


def fetch_kline_full(code, asof):
    out = {}
    for s, e in (("2021-10-01", "2022-12-31"), ("2023-01-01", "2024-12-31"), ("2025-01-01", asof)):
        if s > asof:
            break
        r = fetch_kline(code, s, min(e, asof))
        if r:
            out.update(r)
    return out


# ---------------- 数据更新 ----------------
def update_fin(asof):
    """补齐 asof 之前已过披露截止日的报告期（业绩报表 + 利润表扣非）"""
    import importlib.util as iu
    spec = iu.spec_from_file_location("fin2", os.path.join(HERE, "02_fin.py"))
    m2 = iu.module_from_spec(spec); spec.loader.exec_module(m2)
    spec2 = iu.spec_from_file_location("inc2", os.path.join(HERE, "02b_income.py"))
    m2b = iu.module_from_spec(spec2); spec2.loader.exec_module(m2b)
    need = []
    for y in range(2018, asof.year + 2):
        for md in ("03-31", "06-30", "09-30", "12-31"):
            rd = "%d-%s" % (y, md)
            if avail_date(rd) <= asof.isoformat():
                need.append(rd)
    miss_fin = [rd for rd in need if not os.path.exists(os.path.join(DATA, "fin", rd + ".json"))]
    miss_inc = [rd for rd in need if not os.path.exists(os.path.join(DATA, "income", rd + ".json"))]
    for rd in miss_fin:
        print("  fetch fin", rd, m2.fetch_period(rd), flush=True)
    for rd in miss_inc:
        print("  fetch income", rd, m2b.fetch(rd), flush=True)
    return len(miss_fin) + len(miss_inc)


def update_div(win):
    import importlib.util as iu
    spec = iu.spec_from_file_location("div3", os.path.join(HERE, "03_div.py"))
    m3 = iu.module_from_spec(spec); spec.loader.exec_module(m3)
    n = 0
    for y in win:
        if not os.path.exists(os.path.join(DATA, "div", "%d.json" % y)):
            print("  fetch div", m3.fetch_year(y), flush=True); n += 1
    return n


def update_kline(K, codes, asof):
    """增量更新：只抓最后一段；检测到前复权漂移（除权）则整只重建"""
    asof_s = asof.isoformat()
    todo = []
    for c in codes:
        local = K.get(c) or {}
        last = max(local) if local else None
        if last and last >= asof_s:
            continue
        todo.append((c, last))

    def work(item):
        c, last = item
        if last is None:
            rows = fetch_kline_full(c, asof_s)
            if rows:
                return c, rows, "full"
            return c, None, "fail"
        start = (datetime.date.fromisoformat(last) - datetime.timedelta(days=15)).isoformat()
        rows = fetch_kline(c, start, asof_s)
        if not rows:
            return c, None, "fail"
        local = K.get(c) or {}
        ov = sorted(set(local) & set(rows))
        if ov:
            diffs = [abs(rows[d][1] / local[d][1] - 1) for d in ov[-3:] if local[d][1] > 0]
            if diffs and max(diffs) > 0.005:
                full = fetch_kline_full(c, asof_s)
                if full:
                    return c, full, "rebuild"
        merged = dict(local); merged.update(rows)
        return c, merged, "ok"

    stat = Counter()
    with ThreadPoolExecutor(max_workers=8) as ex:
        for c, rows, msg in ex.map(work, todo):
            stat[msg] += 1
            if rows:
                K[c] = rows
    return stat, len(todo)


# ---------------- 选股 ----------------
def build_pool(op, bt, rd, win, trade_date):
    fin = bt.FIN_BY_CODE
    first_rd = {}
    for c, fbc in fin.items():
        rds = sorted(fbc)
        if rds:
            first_rd[c] = rds[0]
    active = {}
    for c, fbc in fin.items():
        r = fbc.get(rd)
        if not r:
            continue
        if c[0] not in "036":
            continue
        if c.startswith(("688", "689")):
            continue
        name = r.get("SECURITY_NAME_ABBR") or ""
        market = r.get("TRADE_MARKET") or ""
        if "ST" in name or "退" in name or "风险警示" in market:
            continue
        fr = first_rd.get(c, rd)
        if (datetime.date.fromisoformat(str(trade_date)) - datetime.date.fromisoformat(fr)).days < 300 and fr > "2019-06-30":
            continue
        active[c] = r
    scored = []
    for c in active:
        se = sum(op.EPS_FY.get(c, {}).get(y, 0.0) for y in win)
        sc = sum(op.DIV.get(c, {}).get(y, 0.0) for y in win)
        if se <= 0:
            continue
        scored.append((sc / se, c))
    scored.sort(reverse=True)
    n = max(1, int(len(scored) * 0.10))
    return [c for _, c in scored[:n]], len(active), len(scored)


def select(op, bt, pool_codes, rd, win, asof_s, held):
    cands = []
    mcap_min = float(CFG.get("min_mcap") or 0)
    n_mcap = 0
    for c in pool_codes:
        rec = (bt.K.get(c) or {}).get(asof_s)
        if not rec or rec[4] <= 0:
            continue
        m = op.metrics(c, rd, rec[1], win, CFG)
        if not m:
            continue
        if mcap_min > 0:
            fm = (MKT_CAP.get(c) or {}).get("float_mcap")
            # 缺失市值视为未知，不剔除（避免数据未覆盖时误杀）
            if fm is not None and fm < mcap_min:
                n_mcap += 1
                continue
        row = bt.FIN_BY_CODE.get(c, {}).get(rd, {})
        m = dict(m); m["name"] = row.get("SECURITY_NAME_ABBR", "")
        m["price"] = rec[1]
        m["mcap"] = (MKT_CAP.get(c) or {}).get("float_mcap")
        cands.append((c, m))
    if not cands:
        return [], [], [], n_mcap
    order = op.rank_codes(cands, CFG)
    rank = {c: i for i, (c, _) in enumerate(order)}
    N = CFG["N"]; buffer = CFG["buffer"]
    max_per = int(CFG["ind_cap"] * N) if CFG.get("ind_cap") else 0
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
    return order, chosen, rank, n_mcap


def load_positions():
    """回测账本持仓：由 improved_trades.csv 累计买卖股数反推"""
    tr = list(csv.DictReader(open(os.path.join(RES, "improved_trades.csv"), encoding="utf-8-sig")))
    sh = defaultdict(int)
    for t in tr:
        s = int(t["shares"])
        sh[t["code"]] += s if t["side"] == "B" else -s
    pos = {c: v for c, v in sh.items() if v > 0}
    rows = list(csv.DictReader(open(os.path.join(RES, "improved_equity.csv"), encoding="utf-8-sig")))
    return pos, float(rows[-1]["cash"]), rows[-1]["date"]


def load_positions_ledger(path):
    """实盘账本持仓：读工作台写出的 results/ledger_snapshot.json。
    返回 (pos, cash, end_date, names, costs, prices, meta)；快照不存在或未建立账本时返回 None。"""
    if not path or not os.path.exists(path):
        return None
    try:
        d = json.load(open(path, encoding="utf-8"))
    except Exception:
        return None
    if not d.get("exists"):
        return None
    pos, names, costs, prices = {}, {}, {}, {}
    for p in d.get("positions") or []:
        try:
            code = str(p.get("code") or "")
            sh = int(p.get("shares") or 0)
        except (TypeError, ValueError):
            continue
        if not code or sh <= 0:
            continue
        pos[code] = pos.get(code, 0) + sh
        names[code] = p.get("name") or ""
        if p.get("avg_cost") is not None:
            costs[code] = float(p["avg_cost"])
        if p.get("price") is not None:
            prices[code] = float(p["price"])
    return pos, float(d.get("cash") or 0.0), d.get("end_date") or d.get("date") or "", names, costs, prices, d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", default="", help="调仓日 YYYY-MM-DD")
    ap.add_argument("--asof", default="", help="决策基准日 YYYY-MM-DD")
    ap.add_argument("--offline", action="store_true", help="不联网")
    ap.add_argument("--source", choices=("auto", "ledger", "backtest"), default="auto",
                    help="持仓来源：ledger 实盘账本 / backtest 回测账本 / auto 有实盘账本时用实盘")
    ap.add_argument("--ledger", default=os.path.join(RES, "ledger_snapshot.json"),
                    help="实盘账本快照文件（默认 results/ledger_snapshot.json）")
    ap.add_argument("--min-mcap", type=float, default=None,
                    help="流通市值下限（亿元，覆盖规则里的 min_mcap；0 = 关闭）")
    ap.add_argument("--max-single", type=float, default=None,
                    help="单只上限（百分比，如 20 表示 20%%；0 = 不限；覆盖账本/默认配置）")
    args = ap.parse_args()
    if args.min_mcap is not None:
        CFG["min_mcap"] = max(0.0, args.min_mcap)
    if args.max_single is not None and not (0 <= args.max_single <= 100):
        ap.error("--max-single 需在 0~100 之间（百分比）")
    load_mktcap()

    today = datetime.date.today()
    if args.date:
        trade_date = datetime.date.fromisoformat(args.date)
    else:
        trade_date = next_quarter_date(today)
    target_asof = prev_trading_day(trade_date)
    if args.asof:
        asof = datetime.date.fromisoformat(args.asof)
    else:
        asof = min(target_asof, today)
    preview = asof < target_asof
    asof_s = asof.isoformat()

    rd = None
    for y in range(2018, trade_date.year + 1):
        for md in ("03-31", "06-30", "09-30", "12-31"):
            cand = "%d-%s" % (y, md)
            if avail_date(cand) <= asof_s:
                rd = cand
    y = int(asof_s[:4]); m = int(asof_s[5:7])
    yl = y - 1 if m >= 7 else y - 2
    win = [yl - 2, yl - 1, yl]

    print("=" * 64)
    print("调仓日 %s | 决策基准 %s | 财报期 %s | 分红窗口 %s" % (trade_date, asof_s, rd, win))
    print("状态：%s" % ("预演（数据截至 %s，正式版需在 %s 收盘后重跑）" % (asof_s, target_asof)
                     if preview else "正式（决策基准日 = 调仓日前一交易日）"))
    print("=" * 64)

    # ---------------- 持仓来源 ----------------
    src = args.source
    if src == "auto":
        src = "ledger" if os.path.exists(args.ledger) else "backtest"
    led_meta = None
    pos_names, pos_costs, led_prices = {}, {}, {}
    source, source_sig, source_start = "backtest", "", None
    if src == "ledger":
        led = load_positions_ledger(args.ledger)
        if led:
            pos, cash0, pos_date, pos_names, pos_costs, led_prices, led_meta = led
            source = "ledger"
            source_sig = led_meta.get("sig") or ""
            source_start = led_meta.get("start_date")
            lcfg = led_meta.get("config") or {}
            try:
                tn = int(lcfg.get("top_n") or 0)
            except (TypeError, ValueError):
                tn = 0
            if tn in (5, 8, 10, 15, 20):
                CFG["N"] = tn
                CFG["buffer"] = int(tn * 1.5)
            # 单只上限：优先取工作台保存的账本配置
            ms = lcfg.get("max_single")
            if ms is not None:
                try:
                    ms = float(ms)
                    if 0 <= ms <= 1:
                        CFG["max_single"] = ms
                except (TypeError, ValueError):
                    pass
        else:
            print("⚠ 未找到可用的实盘账本快照（%s），回退到回测账本" % args.ledger)
            src = "backtest"
    if src == "backtest":
        pos, cash0, pos_date = load_positions()
        pos_names, pos_costs, led_prices = {}, {}, {}
        source, source_sig, source_start = "backtest", "", None

    # 命令行显式指定单只上限时覆盖账本/默认配置（百分比 → 小数）
    if args.max_single is not None:
        CFG["max_single"] = args.max_single / 100.0

    if source == "ledger":
        if (led_meta or {}).get("pending") or not pos_date:
            print("持仓来源：实盘账本（空仓待启动，起始 %s，期初资金 %.0f，持股上限 %d 只）"
                  % (source_start or "—", cash0, CFG["N"]))
        else:
            print("持仓来源：实盘账本（起始 %s，截至 %s，%d 只，现金 %.0f，持股上限 %d 只）"
                  % (source_start or "—", pos_date or "—", len(pos), cash0, CFG["N"]))
            if pos_date and pos_date < asof_s:
                print("  ⚠ 实盘账本截至 %s，早于决策基准 %s（持仓按最近可得日期，价格按基准日收盘）"
                      % (pos_date, asof_s))
    else:
        print("持仓来源：回测账本（improved_trades.csv，截至 %s，%d 只，现金 %.0f）"
              % (pos_date, len(pos), cash0))

    ms_txt = ("%g%%" % round(CFG["max_single"] * 100, 2)) if CFG.get("max_single") else "不限"
    print("口径：持股上限 %d 只 | 单只上限 %s（默认 10%%，可由工作台配置或 --max-single 覆盖）" % (CFG["N"], ms_txt))

    print("\n[1/5] 更新财报与分红")
    if args.offline:
        print("  offline，跳过")
    else:
        n = update_fin(asof); n += update_div(win)
        print("  新增文件 %d 个" % n)

    spec = importlib.util.spec_from_file_location("op", os.path.join(HERE, "11_opt.py"))
    op = importlib.util.module_from_spec(spec); spec.loader.exec_module(op)
    bt = op.bt

    # 回测账本持仓的名称从财报里补
    if source == "backtest":
        for c in pos:
            row = bt.FIN_BY_CODE.get(c, {}).get(rd, {})
            pos_names[c] = row.get("SECURITY_NAME_ABBR", "")

    print("\n[2/5] 重算红利候选池（支付率前10%）")
    pool_codes, n_active, n_elig = build_pool(op, bt, rd, win, trade_date)
    print("  全市场 active %d | 可评分 %d | 池 %d 只" % (n_active, n_elig, len(pool_codes)))

    print("\n[3/5] 增量更新行情（池内 + 持仓）")
    codes = sorted(set(pool_codes) | set(pos))
    if args.offline:
        print("  offline，跳过")
    else:
        stat, n = update_kline(bt.K, codes, asof)
        print("  待更新 %d 只 → %s" % (n, dict(stat)))

    # 数据源个股更新不同步：取池内股票最新日期的众数作为实际数据日
    dcount = Counter(max(bt.K[c]) for c in codes if bt.K.get(c))
    if dcount:
        data_date = dcount.most_common(1)[0][0]
        if data_date != asof_s:
            why = "本地行情最新为" if args.offline else "数据源尚未全部更新到"
            print("  ⚠ %s %s，实际数据日取 %s（覆盖 %d/%d 只）"
                  % (why, asof_s, data_date, dcount[data_date], len(codes)))
            asof_s = data_date
            asof = datetime.date.fromisoformat(asof_s)

    print("\n[4/5] 选股")
    held = set(pos)
    order, chosen, rank, n_mcap = select(op, bt, pool_codes, rd, win, asof_s, held)
    mcap_txt = (" | 流通市值下限 %.0f 亿剔除 %d 只" % (CFG["min_mcap"], n_mcap)) if CFG.get("min_mcap") else ""
    print("  通过硬条件 %d 只 | 目标名单 %d 只%s" % (len(order), len(chosen), mcap_txt))
    for i, (c, m) in enumerate(order, 1):
        print("  %s%2d %s %-6s %-8s PE %5.2f PEG %5.2f 股息率 %5.2f%% 扣非ROE %5.1f%% 得分 %.3f"
              % ("*" if c in chosen else " ", i, c, m.get("name", ""), m.get("ind", ""),
                 m["pe"], m["peg"], m["dy"], m["roe"], m["score"]))

    print("\n[5/5] 对比持仓，生成计划")
    px = {}
    for c in set(pos) | set(chosen):
        rec = (bt.K.get(c) or {}).get(asof_s)
        px[c] = rec[1] if rec else led_prices.get(c)
    total = cash0 + sum(sh * (px.get(c) or 0) for c, sh in pos.items())
    target = total / len(chosen) if chosen else 0
    if CFG["max_single"]:
        target = min(target, total * CFG["max_single"])

    plan = {"buy": [], "sell": [], "trim": [], "hold": []}
    for c, sh in pos.items():
        if c not in chosen:
            plan["sell"].append({"code": c, "name": pos_names.get(c, ""), "shares": sh, "price": px.get(c)})
    for c in chosen:
        p = px.get(c) or 0
        cur = pos.get(c, 0) * p
        nm = pos_names.get(c, "") or next((m.get("name", "") for cc, m in order if cc == c), "")
        if cur < target * 0.995:
            need = target - cur
            sh_buy = int(need / p / 100) * 100 if p > 0 else 0
            if sh_buy > 0:
                plan["buy"].append({"code": c, "name": nm, "shares": sh_buy, "price": p, "amount": round(sh_buy * p, 2)})
            else:
                plan.setdefault("skip", []).append({
                    "code": c, "name": nm, "shares": 0, "price": p,
                    "reason": ("目标金额 ¥%.0f 不足 1 手（约 ¥%.0f）" % (need, p * 100)) if p > 0 else "无行情价格"})
        elif cur > target * 1.005:
            excess = cur - target
            sh_sell = int(excess / p / 100) * 100 if p > 0 else 0
            plan["trim"].append({"code": c, "name": nm, "shares": sh_sell, "price": p})
        else:
            plan["hold"].append({"code": c, "name": nm, "shares": pos.get(c, 0), "price": p})

    # ---------------- 资金校验 ----------------
    # 计划按当前资金规模测算：目标金额不足 1 手 / 合格标的少于持股上限 / 建仓后现金过高时给出提示
    buy_amt = sum(b["amount"] for b in plan["buy"])
    sell_amt = sum((s.get("shares") or 0) * (s.get("price") or 0) for s in plan["sell"])
    trim_amt = sum((t.get("shares") or 0) * (t.get("price") or 0) for t in plan["trim"])
    lcfg = (led_meta or {}).get("config") or {}
    fb = lcfg.get("fee_buy") if lcfg.get("fee_buy") is not None else 0.001
    fs = lcfg.get("fee_sell") if lcfg.get("fee_sell") is not None else 0.0015
    est_cash = cash0 + sell_amt + trim_amt - buy_amt - buy_amt * fb - (sell_amt + trim_amt) * fs
    est_cash_ratio = (est_cash / total) if total > 0 else 0.0
    skips = plan.get("skip") or []
    fund_warn = []
    if skips:
        names = "、".join("%s（%.2f 元/股，1 手约 ¥%.0f）" % (
            s.get("name") or s["code"], s.get("price") or 0, (s.get("price") or 0) * 100) for s in skips)
        fund_warn.append("目标单只金额 ¥%.0f 不足以买入 1 手，%d 只被跳过：%s" % (target, len(skips), names))
    if chosen and len(chosen) < int(CFG["N"]):
        fund_warn.append("通过硬条件仅 %d 只，少于持股上限 %d 只，本期按 %d 只等权测算" % (
            len(chosen), CFG["N"], len(chosen)))
    min_cap = 0.0
    if chosen:
        max_lot = max((px.get(c) or 0) * 100 for c in chosen)
        w = min(1.0 / len(chosen), CFG["max_single"] or 1.0)
        if max_lot > 0 and w > 0:
            min_cap = max_lot / w
        if skips and min_cap > 0:
            fund_warn.append("按单只上限 %s 计，覆盖全部入选股各 1 手至少需资金 ¥%.0f（约 ¥%.0f 万）" % (
                ms_txt, min_cap, math.ceil(min_cap / 10000)))
    if est_cash_ratio > 0.5:
        fund_warn.append("按此计划建仓后预计现金占比 %.1f%%（留现金 ¥%.0f），显著高于回测平均现金占比（约 34%%）" % (
            est_cash_ratio * 100, est_cash))

    out = {
        "asof": asof_s, "trade_date": trade_date.isoformat(), "preview": preview,
        "rd": rd, "win": win, "rule": CFG,
        "source": source, "source_sig": source_sig, "source_start": source_start,
        "source_end": pos_date, "source_mode": (led_meta or {}).get("mode"),
        "source_pending": bool((led_meta or {}).get("pending")),
        "pool": {"active": n_active, "eligible": n_elig, "size": len(pool_codes)},
        "qualified": len(order), "chosen": chosen,
        "picks": [{"rank": i + 1, "code": c, "name": m.get("name", ""), "ind": m.get("ind", ""),
                   "pe": m["pe"], "peg": m["peg"], "dy": m["dy"], "roe": m["roe"],
                   "ystz": m["ystz"], "g": m["g"], "score": m["score"],
                   "mcap": m.get("mcap"),
                   "in_chosen": c in chosen} for i, (c, m) in enumerate(order)],
        "positions": [{"code": c, "name": pos_names.get(c, ""), "shares": sh,
                       "price": px.get(c), "avg_cost": pos_costs.get(c),
                       "value": round(sh * (px.get(c) or 0), 2)}
                      for c, sh in pos.items()],
        "total": round(total, 2), "cash": round(cash0, 2), "target_per": round(target, 2),
        "fund": {
            "n_chosen": len(chosen),
            "n_buy": len(plan["buy"]),
            "buy_amount": round(buy_amt, 2),
            "sell_amount": round(sell_amt + trim_amt, 2),
            "est_cash": round(est_cash, 2),
            "cash_ratio": round(est_cash_ratio, 4),
            "invested_ratio": round(1 - est_cash_ratio, 4),
            "n_skip": len(skips),
            "min_capital": round(min_cap, 0) if min_cap else None,
            "warnings": fund_warn,
        },
        "plan": plan,
    }
    json.dump(out, open(os.path.join(RES, "next_quarter.json"), "w", encoding="utf-8"),
              ensure_ascii=False, indent=1)

    if source == "ledger":
        if (led_meta or {}).get("pending") or not pos_date:
            print("  持仓来源：实盘账本（空仓待启动，起始 %s）" % (source_start or "—"))
        else:
            print("  持仓来源：实盘账本（起始 %s，截至 %s）" % (source_start or "—", pos_date or "—"))
    else:
        print("  持仓来源：回测账本（improved_trades.csv，截至 %s）" % pos_date)
    print("  总资产 %.0f | 现金 %.0f | 单只目标 %.0f（%.1f%%）"
          % (total, cash0, target, target / total * 100 if total else 0))
    for b in plan["buy"]:
        print("  买入 %s %s %d 股 @ %.2f ≈ %.0f" % (b["code"], b.get("name", ""), b["shares"], b["price"], b["amount"]))
    for s in plan["sell"]:
        print("  卖出 %s %s %d 股 @ %s" % (s["code"], s.get("name", ""), s["shares"], s["price"]))
    for t in plan["trim"]:
        print("  减仓 %s %s %d 股 @ %s" % (t["code"], t.get("name", ""), t["shares"], t["price"]))
    for h in plan["hold"]:
        print("  持有 %s %s %d 股" % (h["code"], h.get("name", ""), h["shares"]))
    for s in plan.get("skip", []):
        print("  跳过 %s %s（%s）" % (s["code"], s.get("name", ""), s.get("reason", "")))
    print("  资金校验：预计买入 %.0f 元（%d 只）→ 建仓后现金 %.0f 元（%.1f%%）"
          % (buy_amt, len(plan["buy"]), est_cash, est_cash_ratio * 100))
    for w in fund_warn:
        print("  ⚠ %s" % w)
    print("\n已写入 results/next_quarter.json")


if __name__ == "__main__":
    main()
