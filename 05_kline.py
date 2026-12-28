# -*- coding: utf-8 -*-
"""阶段5：拉候选池股票的前复权日线（腾讯，3段拼接）"""
import json, os, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
OUT = os.path.join(DATA, "kline")
os.makedirs(OUT, exist_ok=True)
SEGS = (("2021-10-01", "2022-12-31"), ("2022-12-31", "2025-06-30"), ("2025-06-30", "2026-12-27"))

def get(url, timeout=25, retry=3):
    for i in range(retry):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore"))
        except Exception as e:
            time.sleep(1.0 + i)
    return None

def sym(code):
    return ("sh" if code[0] in "69" else "sz") + code

def fetch(code):
    fp = os.path.join(OUT, code + ".json")
    if os.path.exists(fp):
        return code, "cached"
    rows = {}
    for s, e in SEGS:
        d = get("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,%s,%s,640,qfq" % (sym(code), s, e))
        if not d:
            continue
        try:
            k = d["data"][sym(code)]
            kq = k.get("qfqday") or k.get("day") or []
        except Exception:
            kq = []
        for r in kq:
            try:
                rows[r[0]] = [float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])]
            except Exception:
                pass
    if len(rows) < 100:
        return code, "FAIL n=%d" % len(rows)
    json.dump(dict(sorted(rows.items())), open(fp, "w", encoding="utf-8"))
    return code, "ok %d" % len(rows)

def main():
    pool = json.load(open(os.path.join(DATA, "pool.json"), encoding="utf-8"))
    codes = set()
    for v in pool.values():
        codes.update(v["codes"])
    codes = sorted(codes)
    print("codes", len(codes), flush=True)
    fails = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for i, (c, msg) in enumerate(ex.map(fetch, codes)):
            if msg.startswith("FAIL"):
                fails.append((c, msg))
            if i % 100 == 0:
                print(i, c, msg, flush=True)
    print("done fails", len(fails), fails[:20])

if __name__ == "__main__":
    main()
