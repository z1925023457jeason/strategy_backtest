# -*- coding: utf-8 -*-
"""阶段4：交易日历 + 指数 + 每月调仓日的红利候选池（近3年支付率前10%）"""
import json, os, time, urllib.request, datetime, bisect

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")

def get(url, timeout=25, retry=3):
    for i in range(retry):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore"))
        except Exception as e:
            print("retry", e, flush=True); time.sleep(1.5)
    return None

def kline_tencent(sym, segs=(("2021-10-01", "2022-12-31"), ("2022-12-31", "2025-06-30"), ("2025-06-30", "2026-12-27"))):
    rows = {}
    for s, e in segs:
        u = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,%s,%s,640,qfq" % (sym, s, e)
        d = get(u)
        if not d: continue
        try:
            k = d["data"][sym]
            kq = k.get("qfqday") or k.get("day") or []
        except Exception:
            kq = []
        for r in kq:
            rows[r[0]] = [float(x) for x in r[1:6]]
        time.sleep(0.05)
    return dict(sorted(rows.items()))

def load_json(p):
    with open(p, encoding="utf-8") as f:
        return json.load(f)

def main():
    # 1. 指数日历
    idx_path = os.path.join(DATA, "index.json")
    if os.path.exists(idx_path):
        idx = load_json(idx_path)
    else:
        idx = {}
        for name, sym in [("hs300", "sh000300"), ("zzqz", "sh000985"), ("zzhl", "sh000922"), ("sh", "sh000001")]:
            idx[name] = kline_tencent(sym)
            print(name, len(idx[name]), flush=True)
        json.dump(idx, open(idx_path, "w", encoding="utf-8"))
    cal = sorted(idx["hs300"].keys())
    print("calendar", cal[0], cal[-1], len(cal))

    # 2. 月度调仓日：2021-10-15 起，之后每月首个交易日
    rebal = ["2021-10-15"]
    ym_done = {"2021-10"}
    for d in cal:
        ym = d[:7]
        if ym not in ym_done:
            rebal.append(d)
            ym_done.add(ym)
    print("rebal days", len(rebal), rebal[:3], rebal[-3:])

    # 3. 财务与分红
    fin = {}
    for y in range(2018, 2027):
        for md in ("03-31", "06-30", "09-30", "12-31"):
            rd = f"{y}-{md}"
            p = os.path.join(DATA, "fin", rd + ".json")
            if os.path.exists(p):
                fin[rd] = load_json(p)
    div = {}
    for y in range(2018, 2026):
        div[y] = load_json(os.path.join(DATA, "div", "%d.json" % y))

    # 每股现金分红（实施）
    cash = {}   # code -> {year: per_share}
    for y, rows in div.items():
        for r in rows:
            if r.get("ASSIGN_PROGRESS") != "实施分配":
                continue
            b = r.get("PRETAX_BONUS_RMB")
            if b is None:
                continue
            code = r["SECURITY_CODE"]
            cash.setdefault(code, {})
            cash[code][y] = cash[code].get(y, 0.0) + float(b) / 10.0

    # 年报 EPS
    eps = {}    # code -> {year: eps}
    for rd, rows in fin.items():
        if not rd.endswith("12-31"):
            continue
        y = int(rd[:4])
        for r in rows:
            if r.get("BASIC_EPS") is None:
                continue
            eps.setdefault(r["SECURITY_CODE"], {})[y] = float(r["BASIC_EPS"])

    # 首次出现报告期
    all_rds = sorted(fin.keys())
    first_rd = {}
    for rd in all_rds:
        for r in fin[rd]:
            c = r["SECURITY_CODE"]
            if c not in first_rd:
                first_rd[c] = rd

    # 最新期的 ST / 板块信息（近似当前状态）
    latest_rd = max(all_rds)
    # 用调仓日之前已披露的最近报告期作为市场池
    # 每期法定披露截止日（PIT 可用日）：一季报4/30 中报8/31 三季报10/31 年报次年4/30
    def avail_date(rd):
        y, md = int(rd[:4]), rd[5:]
        if md == "03-31": return f"{y}-04-30"
        if md == "06-30": return f"{y}-08-31"
        if md == "09-30": return f"{y}-10-31"
        if md == "12-31": return f"{y+1}-04-30"
        return rd
    rd_done = {rd: avail_date(rd) for rd in all_rds}

    def latest_disclosed(t):
        best = None
        for rd in all_rds:
            d = rd_done.get(rd, "")
            if d and d <= t:
                best = rd
        return best

    def is_st(code, name, market):
        if "ST" in (name or "") or "退" in (name or ""):
            return True
        if market and "风险警示" in market:
            return True
        return False

    pool = {}
    for t in rebal:
        rd = latest_disclosed(t)
        rows = fin[rd]
        active = {}
        for r in rows:
            c = r["SECURITY_CODE"]
            if c[0] not in "036":
                continue
            if c.startswith(("688", "689")):
                continue
            if is_st(c, r.get("SECURITY_NAME_ABBR"), r.get("TRADE_MARKET")):
                continue
            # 上市未满300天近似：首次报告期距 t 小于 300 天
            fr = first_rd.get(c, rd)
            fd = datetime.date.fromisoformat(fr)
            td = datetime.date.fromisoformat(t)
            if (td - fd).days < 300 and fr > "2019-06-30":
                continue
            active[c] = r
        # 窗口
        y = int(t[:4]); m = int(t[5:7])
        yl = y - 1 if m >= 7 else y - 2
        win = [yl - 2, yl - 1, yl]
        scored = []
        for c, r in active.items():
            e = eps.get(c, {})
            cs = cash.get(c, {})
            se = sum(e.get(yy, 0.0) for yy in win)
            sc = sum(cs.get(yy, 0.0) for yy in win)
            if se <= 0:
                continue
            scored.append((sc / se, c, sc, se))
        scored.sort(reverse=True)
        n = max(1, int(len(scored) * 0.10))
        pool[t] = {"rd": rd, "win": win, "active": len(active), "eligible": len(scored), "n": n,
                   "codes": [x[1] for x in scored[:n]]}
        print(t, rd, "win", win, "active", len(active), "elig", len(scored), "top", n, flush=True)

    json.dump(pool, open(os.path.join(DATA, "pool.json"), "w", encoding="utf-8"), ensure_ascii=False)
    allc = set()
    for v in pool.values():
        allc.update(v["codes"])
    print("union codes", len(allc))
    json.dump(rebal, open(os.path.join(DATA, "rebal.json"), "w", encoding="utf-8"))

if __name__ == "__main__":
    main()
