# -*- coding: utf-8 -*-
"""A股交易日历（上交所年度休市安排），供选股 / 工作台 / 每日更新共用。

数据文件 data/trade_cal.json：各年度周一至周五的休市日（来自上交所年度休市安排公告）。
未收录年份回退到「周一至周五且非固定节假日」的近似规则（会在 stderr 提示一次）。

用法：
  python trade_cal.py              # 打印各年度交易日数量与各季度首个交易日
  python trade_cal.py --check      # 用 data/index.json 的实际指数交易日校验
"""
import datetime
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
CAL_PATH = os.path.join(HERE, "data", "trade_cal.json")

# 未收录年份的近似固定节假日（仅当 data/trade_cal.json 缺该年时使用）
_FALLBACK_FIXED = {(1, 1), (1, 2), (1, 3), (5, 1), (5, 2), (5, 3),
                   (10, 1), (10, 2), (10, 3), (10, 4), (10, 5), (10, 6), (10, 7)}

_cache = {"mtime": None, "years": {}}
_warned = set()


def _to_date(d):
    if isinstance(d, datetime.datetime):
        return d.date()
    if isinstance(d, datetime.date):
        return d
    return datetime.date.fromisoformat(str(d)[:10])


def load_calendar():
    """返回 {year(int): set(date)}；按文件 mtime 缓存。"""
    try:
        mt = os.path.getmtime(CAL_PATH)
    except OSError:
        mt = None
    if _cache["mtime"] != mt or not _cache["years"] and mt is not None:
        years = {}
        if mt is not None:
            with open(CAL_PATH, encoding="utf-8") as f:
                doc = json.load(f)
            for y, ds in (doc.get("years") or {}).items():
                years[int(y)] = {datetime.date.fromisoformat(x) for x in ds}
        _cache["mtime"] = mt
        _cache["years"] = years
    return _cache["years"]


def calendar_years():
    return sorted(load_calendar().keys())


def is_trading_day(d):
    d = _to_date(d)
    if d.weekday() >= 5:
        return False
    yset = load_calendar().get(d.year)
    if yset is None:
        if d.year not in _warned:
            _warned.add(d.year)
            sys.stderr.write("⚠ 交易日历未收录 %d 年，回退到固定节假日近似规则\n" % d.year)
        return (d.month, d.day) not in _FALLBACK_FIXED
    return d not in yset


def prev_trading_day(d):
    """d 之前（严格早于 d）最近的交易日。"""
    x = _to_date(d) - datetime.timedelta(days=1)
    while not is_trading_day(x):
        x -= datetime.timedelta(days=1)
    return x


def next_trading_day(d):
    """d 之后（严格晚于 d）最近的交易日。"""
    x = _to_date(d) + datetime.timedelta(days=1)
    while not is_trading_day(x):
        x += datetime.timedelta(days=1)
    return x


def first_trading_day(year, month):
    d = datetime.date(int(year), int(month), 1)
    while not is_trading_day(d):
        d += datetime.timedelta(days=1)
    return d


def quarter_first_days(year):
    """某年 4 个季度调仓日：1/4/7/10 月首个交易日。"""
    return [first_trading_day(year, m) for m in (1, 4, 7, 10)]


def next_quarter_date(today):
    """下一个季度调仓日：季度首月(1/4/7/10)的第一个交易日（严格晚于 today）。"""
    today = _to_date(today)
    for m in (1, 4, 7, 10):
        if m > today.month:
            return first_trading_day(today.year, m)
    return first_trading_day(today.year + 1, 1)


def trading_days(start, end):
    """[start, end] 内的交易日字符串列表（YYYY-MM-DD）。"""
    d = _to_date(start)
    e = _to_date(end)
    out = []
    while d <= e:
        if is_trading_day(d):
            out.append(d.isoformat())
        d += datetime.timedelta(days=1)
    return out


def _check_index():
    path = os.path.join(HERE, "data", "index.json")
    idx = json.load(open(path, encoding="utf-8"))
    ds = sorted(idx["hs300"].keys())
    s, e = datetime.date.fromisoformat(ds[0]), datetime.date.fromisoformat(ds[-1])
    actual = set(ds)
    calc = set(trading_days(s, e))
    miss = sorted(calc - actual)
    extra = sorted(actual - calc)
    print("校验区间 %s ~ %s：指数实际交易日 %d 个，日历推算 %d 个" % (ds[0], ds[-1], len(actual), len(calc)))
    print("日历说开市但指数无数据：%d %s" % (len(miss), miss[:10]))
    print("日历说休市但指数有数据：%d %s" % (len(extra), extra[:10]))
    return not miss and not extra


def main():
    if "--check" in sys.argv:
        ok = _check_index()
        raise SystemExit(0 if ok else 1)
    for y in calendar_years():
        days = [d for d in trading_days("%d-01-01" % y, "%d-12-31" % y)]
        qs = ["%s" % q.isoformat() for q in quarter_first_days(y)]
        print("%d 年交易日 %d 个 | 季度调仓日 %s | 休市(工作日) %d 天"
              % (y, len(days), " / ".join(qs), len(load_calendar()[y])))
    today = datetime.date.today()
    print("今天 %s（%s）| 下一交易日 %s | 下季度调仓日 %s"
          % (today, "交易日" if is_trading_day(today) else "休市",
             next_trading_day(today).isoformat(), next_quarter_date(today).isoformat()))


if __name__ == "__main__":
    main()
