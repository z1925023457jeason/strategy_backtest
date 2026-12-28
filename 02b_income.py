# -*- coding: utf-8 -*-
"""阶段2b：抓取利润表（扣非净利润），补齐季报扣非数据"""
import json, time, urllib.request, urllib.parse, os
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "data", "income")
os.makedirs(OUT, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
      "Referer": "https://data.eastmoney.com/"}
BASE = "https://datacenter-web.eastmoney.com/api/data/v1/get"
COLS = "SECURITY_CODE,REPORT_DATE,PARENT_NETPROFIT,DEDUCT_PARENT_NETPROFIT"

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

def fetch(rd):
    fp = os.path.join(OUT, rd + ".json")
    if os.path.exists(fp):
        return rd, "cached"
    rows = []
    pn = 1
    while True:
        p = {"reportName": "RPT_DMSK_FN_INCOME", "columns": COLS,
             "filter": "(REPORT_DATE='%s')" % rd,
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
        if pn >= (r.get("pages") or 1):
            break
        pn += 1
        time.sleep(0.2)
    keep = {}
    for x in rows:
        c = x.get("SECURITY_CODE") or ""
        if not c or c[0] not in "0369":
            continue
        if x.get("DEDUCT_PARENT_NETPROFIT") is None and x.get("PARENT_NETPROFIT") is None:
            continue
        keep[c] = [x.get("PARENT_NETPROFIT"), x.get("DEDUCT_PARENT_NETPROFIT")]
    json.dump(keep, open(fp, "w", encoding="utf-8"))
    return rd, "rows=%d keep=%d" % (len(rows), len(keep))

if __name__ == "__main__":
    ps = []
    for y in range(2019, 2027):
        for md in ("03-31", "06-30", "09-30", "12-31"):
            rd = "%d-%s" % (y, md)
            if "2019-12-31" <= rd <= "2026-09-30":
                ps.append(rd)
    with ThreadPoolExecutor(max_workers=3) as ex:
        for rd, msg in ex.map(fetch, ps):
            print(rd, msg, flush=True)
