# -*- coding: utf-8 -*-
"""阶段1：抓取全A股票列表（代码、名称、上市日期、市场）"""
import json, time, urllib.request, urllib.parse, os, sys

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
      "Referer": "https://quote.eastmoney.com/"}

def get(url, timeout=30, retry=4):
    for i in range(retry):
        try:
            req = urllib.request.Request(url, headers=UA)
            return json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "ignore"))
        except Exception as e:
            print("retry", i, e, flush=True)
            time.sleep(1.5 * (i + 1))
    raise RuntimeError("failed: " + url)

def main():
    out = []
    pn = 1
    while True:
        params = {
            "pn": pn, "pz": 100, "po": 1, "np": 1, "fltt": 2, "invt": 2,
            "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048",
            "fields": "f12,f14,f13,f26,f100,f20,f21,f9,f23,f2",
        }
        url = ("https://push2.eastmoney.com/api/qt/clist/get?pn=%d&pz=100&po=1&np=1&fltt=2&invt=2"
               "&fs=m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048"
               "&fields=f12,f14,f13,f26,f100,f20,f21,f9,f23,f2") % pn
        d = get(url)
        diff = (d.get("data") or {}).get("diff") or []
        if not diff:
            break
        out.extend(diff)
        total = d["data"]["total"]
        print(f"page {pn} got {len(diff)} total {total} acc {len(out)}", flush=True)
        if len(out) >= total:
            break
        pn += 1
        time.sleep(0.30)
    with open(os.path.join(OUT, "universe_raw.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    print("saved", len(out))

if __name__ == "__main__":
    main()
