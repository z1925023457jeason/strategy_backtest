# -*- coding: utf-8 -*-
"""阶段17：每日增量更新（每交易日 15:35 运行）

流程：
  1. 判断目标日期是否交易日（trade_cal 官方日历；非交易日直接跳过，退出码 0）
  2. 增量更新指数日线（data/index.json：沪深300 / 中证全指 / 中证红利 / 上证指数）
  3. 增量更新关注股票 K 线（持仓 + 下期计划相关股票 + 红利池；--all-pool 时更新整个历史红利池）
  4. 更新流通市值 data/mktcap.json（可选，--no-mktcap 关闭）
  5. 刷新实盘账本（延伸至最新交易日）并写入 position / nav_daily 快照；写 data/.data_ver 让工作台服务端失效缓存

用法：
  python run_daily.py                      # 更新到今天收盘并刷新账本
  python run_daily.py --date 2026-12-28    # 指定日期补跑
  python run_daily.py --force              # 非交易日也执行（补数据用）
  python run_daily.py --all-pool           # 同时更新全部历史红利池股票
  python run_daily.py --no-mktcap          # 不更新流通市值
  python run_daily.py --install-task       # 注册 Windows 计划任务：周一至周五 15:35
  python run_daily.py --remove-task        # 删除计划任务
"""
import argparse
import datetime
import importlib.util
import json
import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
RES = os.path.join(HERE, "results")
WB = os.path.join(HERE, "workbench")
KLINE_DIR = os.path.join(DATA, "kline")
INDEX_PATH = os.path.join(DATA, "index.json")
TASK_NAME = "StrategyDailyUpdate"
TASK_TIME = "15:35"
TASK_BAT = os.path.join(WB, "daily_task.bat")

if HERE not in sys.path:
    sys.path.insert(0, HERE)
if WB not in sys.path:
    sys.path.insert(0, WB)

import trade_cal  # noqa: E402
import run_quarter as rq  # noqa: E402

INDEX_SYMS = [("hs300", "sh000300"), ("zzqz", "sh000985"), ("zzhl", "sh000922"), ("sh", "sh000001")]


def _m16():
    spec = importlib.util.spec_from_file_location("mktcap16", os.path.join(HERE, "16_mktcap.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write_json_atomic(path, obj, indent=None):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=indent, separators=None if indent else (",", ":"))
    os.replace(tmp, path)


# ---------------- 指数 ----------------
def fetch_index_rows(sym, start, end):
    u = ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,%s,%s,640,qfq"
         % (sym, start, end))
    d = rq.get_json(u)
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
            rows[r[0]] = [float(x) for x in r[1:6]]
        except Exception:
            pass
    return rows


def update_index(target):
    """增量更新 data/index.json 的各指数日线（<= target）。返回 (新增天数 dict, 最新日期)。"""
    target_s = target.isoformat()
    try:
        idx = json.load(open(INDEX_PATH, encoding="utf-8"))
    except Exception:
        idx = {}
    added = {}
    latest = ""
    for key, sym in INDEX_SYMS:
        local = idx.get(key) or {}
        last = max(local) if local else None
        if last and last >= target_s:
            added[key] = 0
            latest = max(latest, last)
            continue
        start = ((datetime.date.fromisoformat(last) - datetime.timedelta(days=15)).isoformat()
                 if last else "2021-10-01")
        rows = fetch_index_rows(sym, start, target_s)
        if rows:
            fresh = {d: v for d, v in rows.items() if d <= target_s}
            before = len(local)
            merged = dict(local)
            merged.update(fresh)
            idx[key] = dict(sorted(merged.items()))
            added[key] = len(idx[key]) - before
            latest = max(latest, max(idx[key]) if idx[key] else "")
        else:
            added[key] = 0
            if local:
                latest = max(latest, max(local))
    if any(v > 0 for v in added.values()):
        _write_json_atomic(INDEX_PATH, idx)
    return added, latest


# ---------------- 股票 K 线 ----------------
def watch_codes(all_pool=False, extra=None):
    """关注列表：下期计划相关股票 + 工作台账本持仓 +（可选）历史红利池全部股票。"""
    codes = set(extra or [])
    try:
        nq = json.load(open(os.path.join(RES, "next_quarter.json"), encoding="utf-8"))
        for x in nq.get("positions") or []:
            codes.add(x.get("code"))
        for c in nq.get("chosen") or []:
            codes.add(c)
        for x in nq.get("picks") or []:
            codes.add(x.get("code"))
        for k in ("buy", "sell", "trim", "hold", "skip"):
            for x in (nq.get("plan") or {}).get(k) or []:
                codes.add(x.get("code"))
    except Exception:
        pass
    try:
        wb = os.path.join(WB, "data", "workbench.db")
        if os.path.exists(wb):
            from core import store  # noqa: WPS433
            for p in store.get_positions():
                codes.add(p["code"])
    except Exception as e:  # noqa: BLE001
        sys.stderr.write("⚠ 读取工作台持仓失败：%s\n" % e)
    if all_pool:
        try:
            pool = json.load(open(os.path.join(DATA, "pool.json"), encoding="utf-8"))
            for v in pool.values():
                codes.update(v.get("codes") or [])
        except Exception:
            pass
    return sorted(c for c in codes if c and len(c) == 6 and c.isdigit())


def update_klines(codes, target):
    """增量更新 data/kline/<code>.json（前复权，除权漂移自动整只重建）。返回 (stat, 待更新数, 写入数)。"""
    asof_s = target.isoformat()
    K, orig_last, todo = {}, {}, []
    for c in codes:
        fp = os.path.join(KLINE_DIR, c + ".json")
        rows = None
        if os.path.exists(fp):
            try:
                rows = json.load(open(fp, encoding="utf-8"))
            except Exception:
                rows = None
        K[c] = rows or {}
        last = max(rows) if rows else None
        orig_last[c] = last
        if last is None or last < asof_s:
            todo.append(c)
    if not todo:
        return {}, 0, 0
    stat, n = rq.update_kline(K, codes, target)
    changed = 0
    for c in todo:
        rows = K.get(c)
        if not rows:
            continue
        fp = os.path.join(KLINE_DIR, c + ".json")
        _write_json_atomic(fp, dict(sorted(rows.items())))
        changed += 1
    return stat, n, changed


# ---------------- 账本刷新 ----------------
def refresh_ledger():
    from core import pipeline, store  # noqa: WPS433
    store.init_db()
    try:
        pipeline.migrate_legacy_overrides()
    except Exception:  # noqa: BLE001
        pass
    pipeline.bump_data_version()
    L = pipeline.get_ledger()
    return {
        "exists": bool(L.get("exists")), "pending": bool(L.get("pending")),
        "start_date": L.get("start_date"), "pending_start": L.get("pending") and L.get("start_date"),
        "base_cash": L.get("base_cash"),
        "end_date": L.get("end_date"), "days": len(L.get("dates") or []),
        "live_dates": L.get("live_dates") or [],
        "total": float((L.get("total") or [0])[-1]) if L.get("total") else None,
        "nav": float((L.get("nav") or [0])[-1]) if L.get("nav") else None,
        "cash": float((L.get("cash") or [0])[-1]) if L.get("cash") else None,
        "npos": len(L.get("positions") or []),
        "positions": [{"code": p["code"], "name": p.get("name"), "shares": p.get("shares"),
                       "price": p.get("price"), "mv": p.get("mv")} for p in (L.get("positions") or [])],
        "warnings": L.get("warnings") or [],
        "summary": L.get("summary"),
        "data_version": pipeline.data_version(),
    }


# ---------------- 计划任务（Windows schtasks） ----------------
def install_task(python_exe=None, at=TASK_TIME):
    if os.name != "nt":
        print("当前系统不是 Windows，无法注册计划任务；请在 cron 中添加：")
        print("  %d %d * * 1-5 cd %s && %s run_daily.py" % (int(at.split(":")[1]), int(at.split(":")[0]),
                                                              HERE, python_exe or "python"))
        return False
    py = python_exe or sys.executable
    bat = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        "cd /d \"%s\"\r\n"
        "set PYTHONIOENCODING=utf-8\r\n"
        "echo [%%date%% %%time%%] run_daily >> \"%s\"\r\n"
        "\"%s\" \"%s\" >> \"%s\" 2>&1\r\n"
        % (HERE, os.path.join(RES, "daily.log"), py, os.path.join(HERE, "run_daily.py"),
           os.path.join(RES, "daily.log"))
    )
    with open(TASK_BAT, "w", encoding="utf-8") as f:
        f.write(bat)
    r = subprocess.run(["schtasks", "/Create", "/F", "/SC", "WEEKLY", "/D", "MON,TUE,WED,THU,FRI",
                        "/ST", at, "/TN", TASK_NAME, "/TR", '"%s"' % TASK_BAT],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    out = (r.stdout or "") + (r.stderr or "")
    print(out.strip())
    if r.returncode == 0:
        print("已注册计划任务 %s：周一至周五 %s 运行 %s" % (TASK_NAME, at, TASK_BAT))
        return True
    print("注册计划任务失败（退出码 %d）；可尝试以管理员身份运行，或手动在任务计划程序里添加" % r.returncode)
    return False


def remove_task():
    if os.name != "nt":
        return False
    r = subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    print(((r.stdout or "") + (r.stderr or "")).strip())
    return r.returncode == 0


def task_status():
    if os.name != "nt":
        return None
    r = subprocess.run(["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "LIST"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    if r.returncode != 0:
        return None
    return (r.stdout or "").strip()


# ---------------- 主流程 ----------------
def run_daily(target, force=False, all_pool=False, do_mktcap=True, quiet=False):
    log = []

    def say(msg):
        log.append(msg)
        if not quiet:
            print(msg, flush=True)

    if not trade_cal.is_trading_day(target):
        if not force:
            say("%s 非交易日，跳过（--force 可强制执行）" % target.isoformat())
            return {"skipped": True, "date": target.isoformat(), "log": log}
        say("%s 非交易日，--force 强制执行" % target.isoformat())

    t0 = time.time()
    say("=" * 64)
    say("每日更新 %s（%s）" % (target.isoformat(), time.strftime("%Y-%m-%d %H:%M:%S")))
    job_info = {"date": target.isoformat(), "all_pool": bool(all_pool), "mktcap": bool(do_mktcap)}

    added, latest = update_index(target)
    say("[1/4] 指数日线：%s → 最新 %s" % (added, latest or "—"))

    codes = watch_codes(all_pool=all_pool)
    stat, n_todo, n_changed = update_klines(codes, target) if codes else ({}, 0, 0)
    say("[2/4] 股票 K 线：关注 %d 只，待更新 %d 只 → %s，写入 %d 只"
        % (len(codes), n_todo, dict(stat) if stat else {}, n_changed))
    job_info.update({"watch_codes": len(codes), "kline_todo": n_todo, "kline_changed": n_changed,
                     "kline_stat": dict(stat)})

    if do_mktcap:
        try:
            m16 = _m16()
            fresh = m16.save_mktcap(None, quiet=True)
            say("[3/4] 流通市值：抓到 %d 只 → data/mktcap.json" % len(fresh))
            job_info["mktcap_fetched"] = len(fresh)
        except Exception as e:  # noqa: BLE001
            say("[3/4] 流通市值更新失败：%s" % e)
            log.append("[warn] %s" % e)
    else:
        say("[3/4] 流通市值：跳过（--no-mktcap）")

    try:
        led = refresh_ledger()
        if led["pending"]:
            say("[4/4] 实盘账本：空仓待启动（起始 %s，期初资金 %.0f）" % (led["start_date"], led["base_cash"] or 0))
        elif led["exists"]:
            chg = ""
            s = led.get("summary") or {}
            say("[4/4] 实盘账本：%s 起至 %s（%d 个交易日，延伸 %d 日）| 总资产 %.2f | 净值 %.4f | 现金 %.2f | 持仓 %d 只 | 累计 %+.2f%%"
                % (led["start_date"], led["end_date"], led["days"], len(led.get("live_dates") or []),
                   led["total"] or 0, led["nav"] or 0, led["cash"] or 0, led["npos"],
                   (s.get("total") or 0) * 100))
            for p in led["positions"]:
                say("        %s %s %s 股 @ %s" % (p["code"], p.get("name") or "", p["shares"],
                                                 ("%.2f" % p["price"]) if p.get("price") is not None else "—"))
            for w in led["warnings"][:5]:
                say("        ⚠ %s" % w)
        else:
            say("[4/4] 实盘账本：未建立（无回填成交/起始日），跳过")
        job_info["ledger"] = {k: led[k] for k in ("exists", "pending", "start_date", "end_date", "days",
                                                  "total", "nav", "cash", "npos", "live_dates")}
    except Exception as e:  # noqa: BLE001
        say("[4/4] 刷新实盘账本失败：%s" % e)
        job_info["ledger_error"] = str(e)
        log.append("[error] %s" % e)

    say("完成，用时 %.1fs" % (time.time() - t0))
    return {"skipped": False, "date": target.isoformat(), "info": job_info, "log": log}


def main():
    ap = argparse.ArgumentParser(description="每交易日增量更新行情 / 市值并刷新实盘账本")
    ap.add_argument("--date", default="", help="目标日期 YYYY-MM-DD，默认今天")
    ap.add_argument("--force", action="store_true", help="非交易日也执行")
    ap.add_argument("--all-pool", action="store_true", help="同时更新历史红利池全部股票 K 线")
    ap.add_argument("--no-mktcap", action="store_true", help="不更新流通市值")
    ap.add_argument("--install-task", action="store_true", help="注册 Windows 计划任务（周一至周五 15:35）")
    ap.add_argument("--remove-task", action="store_true", help="删除计划任务")
    ap.add_argument("--task-status", action="store_true", help="查看计划任务状态")
    ap.add_argument("--at", default=TASK_TIME, help="计划任务时间 HH:MM（默认 15:35）")
    args = ap.parse_args()

    if args.install_task:
        install_task(at=args.at)
        return
    if args.remove_task:
        remove_task()
        return
    if args.task_status:
        st = task_status()
        print(st or "尚未注册计划任务 %s" % TASK_NAME)
        return

    target = datetime.date.fromisoformat(args.date) if args.date else datetime.date.today()
    res = run_daily(target, force=args.force, all_pool=args.all_pool, do_mktcap=not args.no_mktcap)
    if res.get("skipped"):
        return
    # 写入工作台 job 表便于查看
    try:
        from core import store  # noqa: WPS433
        store.init_db()
        job = store.create_job("run_daily", res["info"])
        store.update_job(job["id"], "done", log="\n".join(res["log"])[-60000:], finished=True)
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    main()
