# -*- coding: utf-8 -*-
"""阶段16：流通市值（可选规则「流通市值下限」的数据源）

- 数据文件 data/mktcap.json：{code: {name, price, float_mcap, total_mcap, ts}}，单位：亿元
  来源腾讯行情 qt.gtimg.cn（批量 50 只/次，字段 44=流通市值、45=总市值），由 run_daily 每日增量更新。
- 同时把最新流通市值补进 results/prototype_data.json 的每条候选记录第 17 项（下标 16，C.mcap），
  供工作台「规则」页试算按流通市值下限过滤；缺失为 null（不参与过滤）。

用法：
  python 16_mktcap.py                 # 抓取（红利池全部股票）+ 补全 prototype_data
  python 16_mktcap.py --enrich-only   # 只用已有 data/mktcap.json 补全 prototype_data
  python 16_mktcap.py --codes 605098,300932
"""
import argparse
import json
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
RES = os.path.join(HERE, "results")
MKT_PATH = os.path.join(DATA, "mktcap.json")
PROTO_PATH = os.path.join(RES, "prototype_data.json")
UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}


def _sym(code):
    code = str(code).strip()
    if code[0] in "69":
        return "sh" + code
    if code[0] in "48":
        return "bj" + code
    return "sz" + code


def load_mktcap():
    try:
        with open(MKT_PATH, encoding="utf-8") as f:
            return json.load(f).get("data") or {}
    except Exception:  # noqa: BLE001
        return {}


def _fetch_batch(codes, timeout=20, retry=3):
    url = "https://qt.gtimg.cn/q=" + ",".join(_sym(c) for c in codes)
    for i in range(retry):
        try:
            req = urllib.request.Request(url, headers=UA)
            raw = urllib.request.urlopen(req, timeout=timeout).read().decode("gbk", "ignore")
            out = {}
            for line in raw.split(";"):
                line = line.strip()
                if "=" not in line or '="' not in line:
                    continue
                val = line.split('="', 1)[1].rstrip('"')
                p = val.split("~")
                if len(p) < 46:
                    continue
                code = p[2].strip()
                if not code:
                    continue
                try:
                    price = float(p[3]) if p[3] else None
                except ValueError:
                    price = None
                fm = tm = None
                try:
                    fm = round(float(p[44]), 2) if p[44] not in ("", "-") else None
                except ValueError:
                    pass
                try:
                    tm = round(float(p[45]), 2) if p[45] not in ("", "-") else None
                except ValueError:
                    pass
                out[code] = {"name": p[1].strip(), "price": price,
                             "float_mcap": fm, "total_mcap": tm}
            return out
        except Exception as e:  # noqa: BLE001
            if i == retry - 1:
                sys.stderr.write("⚠ 抓取市值失败（%s）：%s\n" % (codes[0] if codes else "", e))
            time.sleep(1.0 + i)
    return {}


def fetch_mktcap(codes, batch=50):
    out = {}
    codes = sorted(set(str(c) for c in codes if str(c).strip()))
    for i in range(0, len(codes), batch):
        out.update(_fetch_batch(codes[i:i + batch]))
        time.sleep(0.05)
    return out


def pool_codes():
    codes = set()
    try:
        pool = json.load(open(os.path.join(DATA, "pool.json"), encoding="utf-8"))
        for v in pool.values():
            codes.update(v.get("codes") or [])
    except Exception:  # noqa: BLE001
        pass
    try:
        nq = json.load(open(os.path.join(RES, "next_quarter.json"), encoding="utf-8"))
        for x in nq.get("picks") or []:
            codes.add(x["code"])
        for x in nq.get("chosen") or []:
            codes.add(x)
        for x in nq.get("positions") or []:
            codes.add(x["code"])
    except Exception:  # noqa: BLE001
        pass
    return sorted(codes)


def save_mktcap(codes=None, quiet=False):
    """抓取并合并写入 data/mktcap.json；codes 为空取红利池全部股票。返回抓到的字典。"""
    codes = list(codes) if codes else pool_codes()
    if not codes:
        return {}
    fresh = fetch_mktcap(codes)
    if not fresh:
        return {}
    old = load_mktcap()
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    for c, v in fresh.items():
        v["ts"] = ts
        old[c] = v
    doc = {"source": "腾讯行情 qt.gtimg.cn（字段 44 流通市值 / 45 总市值，单位亿元）",
           "updated": ts, "count": len(old), "data": old}
    tmp = MKT_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False)
    os.replace(tmp, MKT_PATH)
    if not quiet:
        print("市值数据：请求 %d 只，抓到 %d 只，累计 %d 只 → %s" % (len(codes), len(fresh), len(old), MKT_PATH))
    return fresh


def enrich_prototype(quiet=False):
    """给 prototype_data.json 每条候选记录追加/更新第 17 项（下标 16）= 流通市值（亿元）。"""
    if not os.path.exists(PROTO_PATH):
        print("⚠ 未找到 %s，跳过" % PROTO_PATH)
        return 0
    mc = load_mktcap()
    doc = json.load(open(PROTO_PATH, encoding="utf-8"))
    cands = doc.get("cands") or {}
    total = miss = 0
    for recs in cands.values():
        for rec in recs:
            val = (mc.get(rec[0]) or {}).get("float_mcap")
            if len(rec) <= 16:
                rec.append(val)
            else:
                rec[16] = val
            total += 1
            if val is None:
                miss += 1
    doc.setdefault("meta", {})["mktcap_as_of"] = (json.load(open(MKT_PATH, encoding="utf-8")).get("updated")
                                                 if mc else None)
    tmp = PROTO_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, PROTO_PATH)
    if not quiet:
        print("prototype_data 候选 %d 条：已补流通市值 %d 条，缺失 %d 条" % (total, total - miss, miss))
    return total


def main():
    ap = argparse.ArgumentParser(description="流通市值数据（可选规则：流通市值下限）")
    ap.add_argument("--codes", default="", help="只抓指定代码（逗号分隔），默认红利池全部")
    ap.add_argument("--enrich-only", action="store_true", help="不抓取，只用已有 mktcap.json 补全 prototype_data")
    args = ap.parse_args()
    if not args.enrich_only:
        codes = [c.strip() for c in args.codes.split(",") if c.strip()] or None
        save_mktcap(codes)
    enrich_prototype()


if __name__ == "__main__":
    main()
