# -*- coding: utf-8 -*-
"""阶段2：抓取业绩报表（全市场，按报告期），用于财务筛选 + PIT 披露日"""
import json, time, urllib.request, urllib.parse, os, sys
from concurrent.futures import ThreadPoolExecutor

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "fin")
os.makedirs(OUT, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
      "Referer": "https://data.eastmoney.com/"}
BASE = "https://datacenter-web.eastmoney.com/api/data/v1/get"
COLS = ("SECURITY_CODE,SECURITY_NAME_ABBR,REPORTDATE,NOTICE_DATE,BASIC_EPS,DEDUCT_BASIC_EPS,"
        "WEIGHTAVG_ROE,TOTAL_OPERATE_INCOME,PARENT_NETPROFIT,YSTZ,SJLTZ,BPS,PUBLISHNAME,"
        "TRADE_MARKET,SECURITY_TYPE,DATATYPE")

def get(params, timeout=40, retry=5):
    url = BASE + "?" + urllib.parse.urlencode(params)
    for i in range(retry):
        try:
            req = urllib.request.Request(url, headers=UA)
            return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore"))
        except Exception as e:
            print("retry", i, e, flush=True)
            time.sleep(2.0 * (i + 1))
    return None

def fetch_period(rd):
    fp = os.path.join(OUT, rd + ".json")
    if os.path.exists(fp):
        return rd, "cached"
    rows = []
    pn = 1
    while True:
        p = {"reportName": "RPT_LICO_FN_CPD", "columns": COLS,
             "filter": "(REPORTDATE='%s')" % rd,
             "pageNumber": str(pn), "pageSize": "500",
             "sortColumns": "SECURITY_CODE", "sortTypes": "1",
             "source": "WEB", "client": "WEB"}
        d = get(p)
        if d is None:
            return rd, "ERROR"
        r = d.get("result") or {}
        data = r.get("data") or []
        if not data:
            break
        rows.extend(data)
        pages = r.get("pages") or 1
        if pn >= pages:
            break
        pn += 1
        time.sleep(0.25)
    # 过滤 A股（沪深京）
    keep = []
    for x in rows:
        code = x.get("SECURITY_CODE") or ""
        typ = x.get("SECURITY_TYPE") or ""
        if typ and typ != "A股":
            continue
        if not code or code[0] not in "0369":
            continue
        keep.append(x)
    with open(fp, "w", encoding="utf-8") as f:
        json.dump(keep, f, ensure_ascii=False)
    return rd, f"rows={len(rows)} keep={len(keep)}"

def periods():
    out = []
    for y in range(2019, 2027):
        for md in ("03-31", "06-30", "09-30", "12-31"):
            rd = f"{y}-{md}"
            if "2019-12-31" <= rd <= "2026-09-30":
                out.append(rd)
    return out

if __name__ == "__main__":
    ps = periods()
    print("periods", len(ps), flush=True)
    with ThreadPoolExecutor(max_workers=3) as ex:
        for rd, msg in ex.map(fetch_period, ps):
            print(rd, msg, flush=True)
