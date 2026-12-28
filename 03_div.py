# -*- coding: utf-8 -*-
"""阶段3：抓取分红送配（按报告期年度），用于计算近3年分红率"""
import json, time, urllib.request, urllib.parse, os
from concurrent.futures import ThreadPoolExecutor

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "div")
os.makedirs(OUT, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
      "Referer": "https://data.eastmoney.com/"}
BASE = "https://datacenter-web.eastmoney.com/api/data/v1/get"
COLS = ("SECURITY_CODE,SECURITY_NAME_ABBR,PRETAX_BONUS_RMB,REPORT_DATE,EX_DIVIDEND_DATE,"
        "NOTICE_DATE,BONUS_RATIO,IT_RATIO,TOTAL_SHARES,ASSIGN_PROGRESS,DIVIDENT_RATIO,IMPL_PLAN_PROFILE")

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

def fetch_year(y):
    fp = os.path.join(OUT, str(y) + ".json")
    if os.path.exists(fp):
        return y, "cached"
    rows = []
    pn = 1
    while True:
        p = {"reportName": "RPT_SHAREBONUS_DET", "columns": COLS,
             "filter": "(REPORT_DATE>='%d-01-01')(REPORT_DATE<='%d-12-31')" % (y, y),
             "pageNumber": str(pn), "pageSize": "500",
             "sortColumns": "REPORT_DATE,SECURITY_CODE", "sortTypes": "1,1",
             "source": "WEB", "client": "WEB"}
        d = get(p)
        if d is None:
            return y, "ERROR"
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
    keep = [x for x in rows if x.get("SECURITY_CODE", "") and x["SECURITY_CODE"][0] in "0369"]
    with open(fp, "w", encoding="utf-8") as f:
        json.dump(keep, f, ensure_ascii=False)
    return y, f"rows={len(rows)} keep={len(keep)}"

if __name__ == "__main__":
    ys = list(range(2018, 2026))
    with ThreadPoolExecutor(max_workers=3) as ex:
        for y, msg in ex.map(fetch_year, ys):
            print(y, msg, flush=True)
