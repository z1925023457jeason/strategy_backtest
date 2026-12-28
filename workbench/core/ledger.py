# -*- coding: utf-8 -*-
"""实盘账本重放：以模拟盘计划成交为骨架，叠加人工回填（trade_fill.mode='manual'）与出入金，
按日收盘估值，得到实盘口径的净值、持仓与成交。

口径：
- 期初资金 base_cash：account.base_cash 为空时跟随配置初始资金；
- 账本起始：account.start_date 为空时取首个有回填成交的期次；
- 起始期晚于回测最后一期（如下期调仓日）时为空仓待启动（pending）：期初全现金、无持仓、无历史净值，
  待数据覆盖该期后自动转为正式账本；
- 起始期及之后各期：计划成交默认按计划价全部成交，人工回填的成交按实际价格 / 股数 / 状态 / 费用覆盖；
  未回填的期次按计划价假设成交（回填差异才会体现在实盘曲线上）；
- 回测期之后（如 2027 年起的实盘期）：计划成交为空，逐日按人工成交（trade_fill，plan_key 为空）与收盘价重放；
  若起始日落在回测期之后，不承接模拟盘持仓，期初全现金起步；
- 卖出超过持仓的部分忽略并记入 warnings；未成交（unfilled）不计现金与持仓；
- 现金分红不建模（个股除息不自动入账），如需计入请用 cash_flow：kind=dividend 只增加现金与净值、不折份额；
  kind=fee 同理（amount 为负）；kind=deposit/withdraw/adjust 视为出入金，按当日净值折算份额（units），
  净值 = 总资产 / 份额。
"""
import bisect
import datetime
from collections import defaultdict

ANN_DAYS = 243


def _mdd(series, dates):
    peak = series[0]
    peak_i = 0
    mdd = 0.0
    mi = mj = 0
    for i, v in enumerate(series):
        if v > peak:
            peak = v
            peak_i = i
        dd = v / peak - 1
        if dd < mdd:
            mdd, mi, mj = dd, peak_i, i
    # series 可能比 dates 多一个期初基准点
    off = len(series) - len(dates)
    s = dates[max(0, mi - off)]
    e = dates[max(0, min(len(dates) - 1, mj - off))]
    return mdd, s, e


def _summary(dates, nav, totals, cashs, npos, base_cash, applied_trades):
    n = len(dates)
    series = [1.0] + list(nav)
    mdd, mdd_s, mdd_e = _mdd(series, dates)
    rets = [series[i] / series[i - 1] - 1 for i in range(1, len(series))]
    mu = sum(rets) / len(rets)
    sd = (sum((x - mu) ** 2 for x in rets) / len(rets)) ** 0.5
    ann = nav[-1] ** (ANN_DAYS / n) - 1 if nav[-1] > 0 else -1.0
    vol = sd * (252 ** 0.5)
    sharpe = (ann - 0.02) / vol if vol > 0 else 0.0
    calmar = ann / abs(mdd) if mdd < 0 else 0.0
    # 月度
    mv = {}
    for d, v in zip(dates, nav):
        mv[d[:7]] = v
    ms = sorted(mv)
    mrets = [mv[ms[i]] / mv[ms[i - 1]] - 1 for i in range(1, len(ms))]
    month_win = (sum(1 for x in mrets if x > 0) / len(mrets)) if mrets else 0.0
    # 年度
    yv = {}
    for d, v in zip(dates, nav):
        yv[d[:4]] = v
    ys = sorted(yv)
    yearly = {y: (yv[y] - 1 if i == 0 else yv[y] / yv[ys[i - 1]] - 1) for i, y in enumerate(ys)}
    # 交易
    buy = sell = fees = 0.0
    ntr = 0
    for t in applied_trades:
        if t["status"] == "unfilled" or t["shares"] <= 0:
            continue
        ntr += 1
        fees += t["fee"]
        if t["side"] == "B":
            buy += t["amount"]
        else:
            sell += t["amount"]
    avg_nav = sum(totals) / len(totals)
    years = n / ANN_DAYS
    turn = (buy + sell) / 2 / avg_nav / years if avg_nav > 0 and years > 0 else 0.0
    avg_pos = sum(npos) / len(npos)
    cash_ratio = sum(c / t for c, t in zip(cashs, totals) if t > 0) / len(totals)
    return {
        "total": nav[-1] - 1, "ann": ann, "mdd": mdd, "vol": vol, "sharpe": sharpe,
        "calmar": calmar, "month_win": month_win, "yearly": yearly,
        "mdd_start": mdd_s, "mdd_end": mdd_e,
        "finalNav": totals[-1], "init": base_cash, "fees": fees, "buy": buy, "sell": sell,
        "ntr": ntr, "turn": turn, "avgPos": avg_pos, "cashRatio": cash_ratio,
        "days": n, "start": dates[0], "end": dates[-1],
    }


def _pending(base_cash, cfg, fee_buy, fee_sell, mode, start_date, nav_dates, warnings):
    """空仓待启动：起始期晚于回测最后一期，期初全现金、无持仓、无历史净值。"""
    n = len(nav_dates)
    return {
        "exists": False, "pending": True, "mode": mode, "start_date": start_date,
        "base_cash": base_cash, "top_n": int(cfg["top_n"]), "fee_buy": fee_buy, "fee_sell": fee_sell,
        "dates": [], "nav": [], "total": [], "cash": [], "mv": [], "npos": [],
        "nav_aligned": [None] * n, "total_aligned": [None] * n,
        "cash_aligned": [None] * n, "npos_aligned": [None] * n,
        "start_idx": None, "end_date": None, "positions": [], "trades_by_period": {},
        "holdings_by_period": {}, "summary": None, "warnings": warnings,
        "seeded_from": None, "seed_value": 0.0,
    }


def compute(bs, cfg, account, fills, flows, close_on, is_trade_day=None):
    """返回实盘账本字典；close_on(code, date) -> 前复权收盘价或 None。
    is_trade_day(date_or_str) -> bool，缺省按周一至周五近似。"""
    periods = bs["periods"]
    nav_dates = bs["nav_dates"]
    idx_of = {d: i for i, d in enumerate(nav_dates)}

    def _is_td(x):
        if is_trade_day:
            return bool(is_trade_day(x))
        if not isinstance(x, datetime.date):
            x = datetime.date.fromisoformat(str(x))
        return x.weekday() < 5

    top_n = str(cfg["top_n"])
    variant = bs["variants"][top_n]
    base_cash = float(account.get("base_cash") or cfg["init_cash"])
    fee_buy, fee_sell = float(cfg["fee_buy"]), float(cfg["fee_sell"])
    mode = account.get("mode") or "paper"

    manual = defaultdict(list)
    for f in fills:
        manual[f["period"]].append(f)

    period_dates = {p["d"] for p in periods}
    last_period = periods[-1]["d"] if periods else ""
    explicit = (account.get("start_date") or "").strip()
    warnings = []
    start_period = None
    pending_date = None
    if explicit:
        if explicit in idx_of:
            # 交易日（回测期次或回测期之后的实盘交易日）即可作为起始日
            start_period = explicit
        elif explicit in period_dates:
            start_period = explicit
        elif last_period and explicit > last_period and _is_td(explicit):
            # 尚未有行情覆盖的下期调仓日：空仓待启动
            pending_date = explicit
        elif last_period and explicit > last_period:
            warnings.append("账本起始期 %s 不是交易日，已忽略" % explicit)
        else:
            warnings.append("账本起始期 %s 不在回测期次内，已忽略" % explicit)
    if start_period is None and pending_date:
        # 显式指定的待启动起始日优先于历史回填：账本未开始前不因已有回填记录转为正式账本
        return _pending(base_cash, cfg, fee_buy, fee_sell, mode, pending_date, nav_dates, warnings)
    if start_period is None:
        cand = [d for d in manual if d in idx_of]
        if cand:
            start_period = min(cand)
    if start_period is None:
        return {
            "exists": False, "pending": False, "mode": mode, "start_date": None, "base_cash": base_cash,
            "top_n": int(cfg["top_n"]), "fee_buy": fee_buy, "fee_sell": fee_sell,
            "dates": [], "nav": [], "total": [], "cash": [], "mv": [], "npos": [],
            "nav_aligned": [None] * len(nav_dates), "total_aligned": [None] * len(nav_dates),
            "cash_aligned": [None] * len(nav_dates), "npos_aligned": [None] * len(nav_dates),
            "start_idx": None, "end_date": None, "positions": [], "trades_by_period": {},
            "holdings_by_period": {}, "summary": None, "warnings": warnings,
            "seeded_from": None, "seed_value": 0.0,
        }

    if start_period not in idx_of:
        warnings.append("账本起始期 %s 不是交易日，已忽略" % start_period)
        return compute(bs, cfg, dict(account, start_date=None), fills, flows, close_on, is_trade_day)
    start_idx = idx_of[start_period]
    period_by_d = {p["d"]: p for p in periods}

    flows_by_d = defaultdict(list)
    for c in flows:
        flows_by_d[c["date"]].append(c)

    n_all = len(nav_dates)
    nav_aligned = [None] * n_all
    total_aligned = [None] * n_all
    cash_aligned = [None] * n_all
    npos_aligned = [None] * n_all

    cash = base_cash
    units = base_cash
    pos = {}            # code -> {shares, avg_cost, open_date, last_buy_date, name}
    trades_by_period = {}
    holdings_by_period = {}
    last_snapshot = []
    applied_all = []

    # 代码 → 名称（bootstrap 里 names 是索引数组）
    names = bs.get("names") or []
    name_map = {}
    for trs in (variant.get("trades") or {}).values():
        for t in trs:
            nm = t[1]
            name_map[t[0]] = names[nm] if isinstance(nm, int) and 0 <= nm < len(names) else str(nm)
    for hs in (variant.get("holdings") or {}).values():
        for h in hs:
            if h[0] not in name_map:
                nm = h[1]
                name_map[h[0]] = names[nm] if isinstance(nm, int) and 0 <= nm < len(names) else str(nm)

    # 期初状态：起始日为回测期次之一且非首期时，继承模拟盘上一期持仓（按资金等比缩放），剩余为现金；
    # 首期或起始日在回测期之后（如 2027-01-04 起的实盘期）则全现金起步
    k_scale = base_cash / float(bs["meta"]["init_cash"])
    pi = next((j for j, p in enumerate(periods) if p["d"] == start_period), None)
    seeded_from = None
    seed_val = 0.0
    if pi is not None and pi > 0:
        seeded_from = periods[pi - 1]["d"]
        prev_day = nav_dates[start_idx - 1] if start_idx > 0 else start_period
        for h in (variant["holdings"].get(seeded_from) or []):
            code = h[0]
            sh = int(round(int(h[2]) * k_scale))
            if sh <= 0:
                continue
            px = close_on(code, prev_day) or float(h[4] or h[3])
            pos[code] = {"shares": sh, "avg_cost": float(h[3] or px),
                         "open_date": h[9] or seeded_from, "last_buy_date": h[9] or seeded_from,
                         "name": name_map.get(code, code)}
            seed_val += sh * px
        if seed_val > base_cash and seed_val > 0:
            factor = base_cash / seed_val
            seed_val = 0.0
            for code in list(pos):
                pos[code]["shares"] = int(pos[code]["shares"] * factor)
                if pos[code]["shares"] <= 0:
                    pos.pop(code)
                    continue
                px = close_on(code, prev_day) or pos[code]["avg_cost"]
                seed_val += pos[code]["shares"] * px
        cash = base_cash - seed_val
    for c in flows:
        if c["date"] < start_period:
            warnings.append("%s 的出入金早于账本起始日 %s，未计入" % (c["date"], start_period))

    for i in range(start_idx, n_all):
        d = nav_dates[i]
        nav_prev = nav_aligned[i - 1] if i > start_idx and nav_aligned[i - 1] else 1.0

        # 1) 现金流：出入金按前一日净值折份额；分红 / 费用只影响现金与净值，不折份额
        for c in flows_by_d.get(d, []):
            amt = float(c["amount"])
            kind = c.get("kind") or ("deposit" if amt > 0 else "withdraw")
            if kind in ("dividend", "fee"):
                cash += amt
                if cash < -1e-6 and pos:
                    warnings.append("%s %s %.2f 后现金为负（%.2f）"
                                    % (d, "费用" if kind == "fee" else "分红", amt, cash))
                continue
            if units + amt / nav_prev <= 0:
                warnings.append("%s 出金 %.2f 超过账户资产，已忽略" % (d, amt))
                continue
            units += amt / nav_prev
            cash += amt

        # 2) 调仓日成交（计划成交 + 回填）；非调仓日只应用手工补录成交（回测期之后的实盘期）
        mlist = manual.get(d, [])
        traded_today = d in period_by_d or bool(mlist)
        if traded_today:
            plan = variant["trades"].get(d) or []
            plan_keys = {}
            for j, t in enumerate(plan):
                plan_keys["%s_%s_%d" % (t[0], t[2], j)] = j
            mmap = {}
            for f in mlist:
                k = f.get("plan_key")
                if k and k in plan_keys and k not in mmap:
                    mmap[k] = f
            applied = []
            for j, t in enumerate(plan):
                code, side, px, sh, reason = t[0], t[2], float(t[3]), int(t[4]), t[6]
                nm = name_map.get(code, code)
                key = "%s_%s_%d" % (code, side, j)
                f = mmap.get(key)
                if f is not None:
                    if f["status"] == "unfilled":
                        applied.append({"key": key, "code": code, "name": nm, "side": side,
                                        "price": px, "shares": 0, "amount": 0.0, "fee": 0.0,
                                        "status": "unfilled", "source": "fill", "reason": reason,
                                        "trade_time": f.get("trade_time") or d})
                        continue
                    p = float(f["price"])
                    s = int(f["shares"])
                    fee = float(f["fee"] or 0.0)
                    tt = f.get("trade_time") or d
                    src = "fill"
                else:
                    p, s = px, sh
                    fee = p * s * (fee_buy if side == "B" else fee_sell)
                    tt = d
                    src = "plan"
                amt = p * s
                applied.append({"key": key, "code": code, "name": nm, "side": side,
                                "price": round(p, 4), "shares": s, "amount": round(amt, 2),
                                "fee": round(fee, 2), "status": "filled" if src == "plan" else f["status"],
                                "source": src, "reason": reason, "trade_time": tt})
                cash = _apply(pos, side, code, nm, s, p, fee, d, cash, warnings)
            # 无计划的手工补录（plan_key 为空或匹配不到计划）
            for f in mlist:
                k = f.get("plan_key")
                if k and k in plan_keys:
                    continue
                if f["status"] == "unfilled" or int(f["shares"]) <= 0:
                    continue
                p = float(f["price"])
                s = int(f["shares"])
                fee = float(f["fee"] or 0.0)
                nm = name_map.get(f["code"], f["code"])
                applied.append({"key": k, "code": f["code"], "name": nm, "side": f["side"],
                                "price": round(p, 4), "shares": s, "amount": round(p * s, 2),
                                "fee": round(fee, 2), "status": f["status"], "source": "fill",
                                "reason": "manual", "trade_time": f.get("trade_time") or d})
                cash = _apply(pos, f["side"], f["code"], nm, s, p, fee, d, cash, warnings)
            if d in period_by_d or applied:
                trades_by_period[d] = applied
            applied_all.extend(applied)

        # 3) 收盘估值
        mv = 0.0
        px_of = {}
        for code, p in pos.items():
            px = close_on(code, d)
            if px is None or px <= 0:
                px = p["avg_cost"]
            px_of[code] = px
            mv += p["shares"] * px
        total = cash + mv
        nav = total / units if units > 0 else 0.0
        nav_aligned[i] = nav
        total_aligned[i] = total
        cash_aligned[i] = cash
        npos_aligned[i] = len(pos)

        if d in period_by_d or d in trades_by_period:
            snap = []
            for code, p in pos.items():
                px = px_of.get(code, p["avg_cost"])
                val = p["shares"] * px
                snap.append({"code": code, "name": p["name"], "shares": p["shares"],
                             "avg_cost": round(p["avg_cost"], 4), "price": round(px, 4),
                             "mv": round(val, 2),
                             "pnl_pct": round((px / p["avg_cost"] - 1) * 100, 2) if p["avg_cost"] > 0 else 0.0,
                             "weight": round(val / total * 100, 2) if total > 0 else 0.0,
                             "open_date": p["open_date"], "last_buy_date": p["last_buy_date"]})
            snap.sort(key=lambda x: -x["mv"])
            holdings_by_period[d] = snap
            last_snapshot = snap

    sl = slice(start_idx, n_all)
    dates = nav_dates[sl]
    nav = nav_aligned[sl]
    totals = total_aligned[sl]
    cashs = cash_aligned[sl]
    npos = npos_aligned[sl]
    summary = _summary(dates, nav, totals, cashs, npos, base_cash, applied_all)

    return {
        "exists": True, "pending": False, "mode": mode, "start_date": dates[0], "base_cash": base_cash,
        "top_n": int(cfg["top_n"]), "fee_buy": fee_buy, "fee_sell": fee_sell,
        "dates": dates, "nav": nav, "total": totals, "cash": cashs, "mv": [t - c for t, c in zip(totals, cashs)],
        "npos": npos,
        "nav_aligned": nav_aligned, "total_aligned": total_aligned,
        "cash_aligned": cash_aligned, "npos_aligned": npos_aligned,
        "start_idx": start_idx, "end_date": dates[-1],
        "positions": last_snapshot, "trades_by_period": trades_by_period,
        "holdings_by_period": holdings_by_period, "summary": summary,
        "warnings": warnings[:50],
        "seeded_from": seeded_from, "seed_value": round(seed_val, 2),
    }


def _apply(pos, side, code, name, shares, price, fee, date, cash, warnings):
    if shares <= 0:
        return cash
    p = pos.get(code)
    if side == "B":
        if p is None:
            p = pos[code] = {"shares": 0, "avg_cost": 0.0, "open_date": date,
                             "last_buy_date": date, "name": name}
        new_sh = p["shares"] + shares
        p["avg_cost"] = (p["avg_cost"] * p["shares"] + price * shares + fee) / new_sh
        p["shares"] = new_sh
        p["last_buy_date"] = date
        p["name"] = name or p["name"]
        return cash - price * shares - fee
    held = p["shares"] if p else 0
    if shares > held:
        warnings.append("%s %s 卖出 %d 股超过持仓 %d 股，超出部分未计入" % (date, code, shares, held))
        shares = held
    if shares <= 0:
        return cash
    p["shares"] -= shares
    if p["shares"] == 0:
        pos.pop(code, None)
    return cash + price * shares - fee
