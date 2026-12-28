# -*- coding: utf-8 -*-
"""数据管道：读取回测产物、实盘账本重放、后台执行 run_quarter.py 选股脚本。"""
import bisect
import hashlib
import json
import os
import subprocess
import sys
import threading
import time

from . import ledger, store

HERE = os.path.dirname(os.path.abspath(__file__))
WB_DIR = os.path.abspath(os.path.join(HERE, ".."))
SB_DIR = os.path.abspath(os.path.join(WB_DIR, ".."))          # strategy_backtest
RES_DIR = os.path.join(SB_DIR, "results")
KLINE_DIR = os.path.join(SB_DIR, "data", "kline")
DATA_DIR = os.path.join(SB_DIR, "data")
INDEX_PATH = os.path.join(DATA_DIR, "index.json")
DATA_VER_PATH = os.path.join(WB_DIR, "data", ".data_ver")
RUN_QUARTER = os.path.join(SB_DIR, "run_quarter.py")
LEDGER_SNAPSHOT = os.path.join(RES_DIR, "ledger_snapshot.json")

if SB_DIR not in sys.path:
    sys.path.insert(0, SB_DIR)
import trade_cal  # noqa: E402  交易日历（data/trade_cal.json）

is_trading_day = trade_cal.is_trading_day

# 持股上限可选值（与 13_proto_data.py 的 VARIANTS 一致）
VARIANT_LIST = [5, 8, 10, 15, 20]

_cache = {"mtime": None, "data": None}
_ledger_cache = {"key": None, "data": None}
_kline_cache = {}
_kline_version = {"ver": None}
_lock = threading.RLock()


def _read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def load_bootstrap():
    """prototype_data.json（按 mtime 缓存，避免每次请求重复解析 1.2MB JSON）"""
    path = os.path.join(RES_DIR, "prototype_data.json")
    mt = os.path.getmtime(path)
    with _lock:
        if _cache["mtime"] != mt or _cache["data"] is None:
            _cache["data"] = _read_json(path)
            _cache["mtime"] = mt
        return _cache["data"]


def default_config():
    meta = load_bootstrap()["meta"]
    return {"init_cash": meta["init_cash"], "fee_buy": meta["fee_buy"],
            "fee_sell": meta["fee_sell"], "top_n": meta["default_N"],
            "max_single": float(meta.get("max_single", store.DEFAULT_MAX_SINGLE))}


def effective_config():
    return store.get_config() or default_config()


def next_quarter():
    path = os.path.join(RES_DIR, "next_quarter.json")
    if not os.path.exists(path):
        ready, pending, start, cash = _ledger_state()
        return {"exists": False, "data": None, "updated_at": None,
                "ledger_exists": ready, "ledger_pending": pending,
                "ledger_start": start, "ledger_cash": cash,
                "preferred_source": "ledger" if ready else "backtest"}
    data = _read_json(path)
    out = {"exists": True, "data": data,
           "updated_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(os.path.getmtime(path)))}
    # 当前实盘账本状态：判断计划是否落后于账本、以及默认应使用的持仓来源
    led_exists, led_pending, led_start, led_cash = _ledger_state()
    cur_sig = ""
    try:
        L = get_ledger()
        if _ledger_ready(L):
            cur_sig = _snapshot_sig(L)
    except Exception:  # noqa: BLE001
        pass
    out["ledger_exists"] = led_exists
    out["ledger_pending"] = led_pending
    out["ledger_start"] = led_start
    out["ledger_cash"] = led_cash
    out["preferred_source"] = "ledger" if led_exists else "backtest"
    latest = _market_date()
    out["market_date"] = latest
    try:
        td = str(data.get("trade_date") or "")
        out["final_asof"] = str(trade_cal.prev_trading_day(td)) if td else ""
    except Exception:  # noqa: BLE001
        out["final_asof"] = ""
    reasons = []
    if data.get("source") == "ledger":
        if led_exists and data.get("source_sig") and data.get("source_sig") != cur_sig:
            reasons.append("实盘账本已变化（回填成交 / 配置 / 出入金 / 期初设置）")
        elif not led_exists:
            reasons.append("实盘账本当前不可用")
    asof = str(data.get("asof") or "")
    if latest and asof and asof < latest:
        reasons.append("行情数据已更新至 %s，当前计划决策基准仍为 %s" % (latest, asof))
    out["stale"] = bool(reasons)
    out["stale_reason"] = "；".join(reasons)
    out["data_stale"] = bool(latest and asof and asof < latest)
    out["preview"] = bool(data.get("preview"))
    return out


def _market_date():
    """本地行情最新交易日（data/index.json 沪深 300 的最后一个交易日）。"""
    try:
        idx = _read_json(INDEX_PATH)
        ds = sorted((idx.get("hs300") or {}).keys())
        return ds[-1] if ds else ""
    except Exception:  # noqa: BLE001
        return ""


def next_trade_date():
    """下期调仓日（来自 results/next_quarter.json，没有则返回空串）。"""
    path = os.path.join(RES_DIR, "next_quarter.json")
    if not os.path.exists(path):
        return ""
    try:
        return str(_read_json(path).get("trade_date") or "")
    except Exception:  # noqa: BLE001
        return ""


def _ledger_ready(L):
    """账本是否可用：已成立（exists）或空仓待启动（pending）。"""
    return bool(L.get("exists") or L.get("pending"))


def _ledger_state():
    """返回 (可用, 待启动, 待启动起始日, 待启动期初资金)。"""
    try:
        L = get_ledger()
    except Exception:  # noqa: BLE001
        return False, False, None, None
    ready = _ledger_ready(L)
    pending = bool(L.get("pending"))
    return ready, pending, (L.get("start_date") if pending else None), (
        round(float(L.get("base_cash") or 0), 2) if pending else None)


def _snapshot_sig(L):
    """实盘账本内容指纹：持仓（代码/股数/成本）+ 现金/期初资金 + 截止日/起始日 + 持股上限。"""
    if L.get("pending"):
        payload = {"pending": True, "start": L.get("start_date"),
                   "cash": round(float(L.get("base_cash") or 0), 2),
                   "top_n": (L.get("config") or {}).get("top_n"),
                   "max_single": (L.get("config") or {}).get("max_single"), "pos": []}
    else:
        payload = {
            "end": L.get("end_date"),
            "cash": round(float(L.get("cash")[-1]) if L.get("cash") else 0.0, 2),
            "top_n": (L.get("config") or {}).get("top_n"),
            "max_single": (L.get("config") or {}).get("max_single"),
            "pos": sorted([p["code"], int(p["shares"]), round(float(p.get("avg_cost") or 0), 4)]
                          for p in (L.get("positions") or [])),
        }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()[:16]


def ledger_snapshot():
    """把当前实盘账本整理成 run_quarter.py 可读的快照（持仓、现金、配置、指纹）。"""
    L = get_ledger()
    if not _ledger_ready(L):
        return {"exists": False, "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "sig": "", "positions": []}
    if L.get("pending"):
        cash = round(float(L.get("base_cash") or 0), 2)
        return {
            "exists": True, "pending": True,
            "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "start_date": L.get("start_date"), "end_date": "",
            "mode": L.get("mode"), "base_cash": L.get("base_cash"),
            "cash": cash, "total": cash,
            "config": L.get("config"), "positions": [],
            "sig": _snapshot_sig(L),
        }
    return {
        "exists": True, "pending": False,
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "start_date": L.get("start_date"), "end_date": L.get("end_date"),
        "mode": L.get("mode"), "base_cash": L.get("base_cash"),
        "cash": round(float(L["cash"][-1]), 2), "total": round(float(L["total"][-1]), 2),
        "config": L.get("config"),
        "positions": [{"code": p["code"], "name": p.get("name", ""), "shares": p["shares"],
                       "avg_cost": p.get("avg_cost"), "price": p.get("price"),
                       "mv": p.get("mv"), "weight": p.get("weight"),
                       "open_date": p.get("open_date")} for p in (L.get("positions") or [])],
        "sig": _snapshot_sig(L),
    }


def write_ledger_snapshot():
    """写出 results/ledger_snapshot.json（内容未变不重写），返回快照字典。"""
    snap = ledger_snapshot()
    raw = json.dumps(snap, ensure_ascii=False, indent=1)
    old = None
    if os.path.exists(LEDGER_SNAPSHOT):
        try:
            old = open(LEDGER_SNAPSHOT, encoding="utf-8").read()
        except Exception:  # noqa: BLE001
            old = None
    if old != raw:
        tmp = LEDGER_SNAPSHOT + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(raw)
        os.replace(tmp, LEDGER_SNAPSHOT)
    return snap


# ---------- 实盘账本 ----------
def data_version():
    """数据版本标识：data/index.json mtime + data/.data_ver（run_daily 更新行情后写入）。
    用于让长驻服务在每日更新后失效账本缓存并重读 K 线。"""
    idx_mt = 0.0
    try:
        idx_mt = os.path.getmtime(INDEX_PATH)
    except OSError:
        pass
    ver = "0"
    try:
        with open(DATA_VER_PATH, encoding="utf-8") as f:
            ver = f.read().strip() or "0"
    except OSError:
        pass
    return "%s|%s" % (idx_mt, ver)


def bump_data_version():
    """更新 data/.data_ver（由 run_daily 或手工刷新后调用）。"""
    os.makedirs(os.path.dirname(DATA_VER_PATH), exist_ok=True)
    with open(DATA_VER_PATH, "w", encoding="utf-8") as f:
        f.write(time.strftime("%Y%m%d%H%M%S"))


def live_extra_dates(bs=None):
    """回测数据截止日之后的实盘交易日（来自 data/index.json 的指数交易日，升序）。"""
    bs = bs or load_bootstrap()
    base = bs.get("nav_dates") or []
    if not base:
        return []
    last = base[-1]
    try:
        idx = _read_json(INDEX_PATH)
        ds = sorted((idx.get("hs300") or {}).keys())
    except Exception:  # noqa: BLE001
        ds = []
    return [d for d in ds if d > last]


def ledger_bs():
    """带实盘延伸交易日的 bootstrap 视图（复制 nav_dates，不改缓存）；返回 (bs_view, extra)。"""
    bs = load_bootstrap()
    extra = live_extra_dates(bs)
    if not extra:
        return bs, []
    out = dict(bs)
    out["nav_dates"] = list(bs["nav_dates"]) + extra
    return out, extra


def _close_loader():
    """返回 close_on(code, date)：读 data/kline/{code}.json（[open, close, high, low, vol]），取 <= date 的最近收盘价。"""
    def close_on(code, d):
        ent = _kline_cache.get(code)
        if ent is None:
            path = os.path.join(KLINE_DIR, "%s.json" % code)
            try:
                raw = _read_json(path)
                ds = sorted(raw)
                closes = [float(raw[x][1]) for x in ds]
                ent = (ds, closes)
            except Exception:  # noqa: BLE001
                ent = ([], [])
            _kline_cache[code] = ent
        ds, closes = ent
        if not ds:
            return None
        j = bisect.bisect_right(ds, d) - 1
        return closes[j] if j >= 0 else None
    return close_on


def get_ledger():
    bs, extra = ledger_bs()
    dv = data_version()
    with _lock:
        if _kline_version["ver"] != dv:
            _kline_cache.clear()
            _kline_version["ver"] = dv
    cfg = effective_config()
    acct = store.get_account()
    fills = store.list_fills()
    flows = store.list_cash_flows()
    sig = json.dumps([
        cfg["init_cash"], cfg["fee_buy"], cfg["fee_sell"], cfg["top_n"],
        cfg.get("max_single"),
        acct.get("mode"), acct.get("base_cash"), acct.get("start_date"),
        [(f["period"], f["plan_key"], f["code"], f["side"], f["price"], f["shares"], f["fee"], f["status"]) for f in fills],
        [(c["date"], c["amount"], c.get("kind")) for c in flows],
        dv, extra,
    ], ensure_ascii=False)
    with _lock:
        if _ledger_cache["key"] == sig and _ledger_cache["data"] is not None:
            data = _ledger_cache["data"]
        else:
            data = ledger.compute(bs, cfg, acct, fills, flows, _close_loader(),
                                  is_trade_day=is_trading_day)
            data["fills"] = fills
            data["cash_flows"] = flows
            data["live_dates"] = extra
            data["base_n"] = len(bs["nav_dates"]) - len(extra)
            data["config"] = {"init_cash": cfg["init_cash"], "fee_buy": cfg["fee_buy"],
                              "fee_sell": cfg["fee_sell"], "top_n": cfg["top_n"],
                              "max_single": cfg.get("max_single")}
            data["generated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            nav_rows = []
            for d, t, c, m, n, nav in zip(data["dates"], data["total"], data["cash"], data["mv"],
                                          data["npos"], data["nav"]):
                nav_rows.append({"date": d, "total": t, "cash": c, "mv": m, "npos": n,
                                 "units": (t / nav) if nav else 0.0, "nav": nav})
            try:
                store.replace_ledger_snapshot(data["positions"] if data["exists"] else [], nav_rows)
            except Exception as e:  # noqa: BLE001
                data["warnings"] = list(data.get("warnings") or []) + ["账本快照写库失败：%s" % e]
            _ledger_cache["key"] = sig
            _ledger_cache["data"] = data
    return data


def fills_from_overrides(period, ov):
    """兼容旧版 PUT /api/fills：{key: price} → trade_fill 行（按当前持股上限变体的计划股数补全）。"""
    cfg = effective_config()
    variant = load_bootstrap()["variants"][str(cfg["top_n"])]
    plan = variant["trades"].get(period) or []
    out = []
    for j, t in enumerate(plan):
        key = "%s_%s_%d" % (t[0], t[2], j)
        if key not in ov:
            continue
        price = float(ov[key])
        sh = int(t[4])
        fee = price * sh * (cfg["fee_buy"] if t[2] == "B" else cfg["fee_sell"])
        out.append({"plan_key": key, "code": t[0], "side": t[2], "trade_time": period,
                    "price": price, "shares": sh, "amount": price * sh, "fee": round(fee, 2),
                    "status": "filled", "note": "旧版回填迁移"})
    return out


def migrate_legacy_overrides():
    """把旧表 fill_override 的成交价回填迁入 trade_fill（mode='manual'），随后删除旧表。"""
    ov = store.legacy_overrides()
    migrated = 0
    if ov:
        for period, mp in ov.items():
            fills = fills_from_overrides(period, mp)
            if fills:
                store.set_period_fills(period, fills)
                migrated += len(fills)
    store.drop_legacy_overrides()
    return migrated


# ---------- 后台任务 ----------
def _run_quarter_job(jid, cmd):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    try:
        proc = subprocess.run(cmd, cwd=SB_DIR, capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=1800, env=env)
        log = (proc.stdout or "") + (("\n[stderr]\n" + proc.stderr) if proc.stderr else "")
        status = "done" if proc.returncode == 0 else "failed"
        if proc.returncode != 0:
            log += "\n[exit code %d]" % proc.returncode
        store.update_job(jid, status, log=log[-60000:], finished=True)
    except subprocess.TimeoutExpired:
        store.update_job(jid, "failed", log="运行超时（1800 秒）", finished=True)
    except Exception as e:  # noqa: BLE001
        store.update_job(jid, "failed", log="启动脚本失败：%s" % e, finished=True)


def start_quarter_job(offline=True, date="", asof="", source="auto"):
    """启动后台选股任务；已有运行中的任务时返回 (None, running_job)。
    source: auto（有实盘账本用实盘）/ ledger / backtest。"""
    with _lock:
        running = store.running_job("run_quarter")
        if running:
            return None, running
        params = {"offline": bool(offline), "date": date or "", "asof": asof or "",
                  "source": source or "auto"}
        job = store.create_job("run_quarter", params)
    cmd = [sys.executable, RUN_QUARTER]
    if offline:
        cmd.append("--offline")
    if date:
        cmd += ["--date", date]
    if asof:
        cmd += ["--asof", asof]
    # 单只上限以工作台配置为准（百分比，0 = 不限），显式传给 run_quarter.py
    ms = effective_config().get("max_single")
    if ms is not None:
        cmd += ["--max-single", ("%g" % round(float(ms) * 100, 4))]
    if source in ("ledger", "backtest"):
        if source == "ledger":
            try:
                write_ledger_snapshot()
            except Exception as e:  # noqa: BLE001
                print("⚠ 写实盘账本快照失败：%s" % e)
        cmd += ["--source", source, "--ledger", LEDGER_SNAPSHOT]
    t = threading.Thread(target=_run_quarter_job, args=(job["id"], cmd), daemon=True)
    t.start()
    return store.get_job(job["id"]), None
