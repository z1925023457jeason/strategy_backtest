# -*- coding: utf-8 -*-
"""SQLite 存储层：配置、规则版本、实盘账本（trade_fill / cash_flow / position / nav_daily）、任务记录。

表结构与 docs/field_design.md 的口径保持一致：
- account     账户与当前口径（paper / manual）
- trade_fill  实际成交（人工回填的实盘成交；mode=manual）
- cash_flow   出入金 / 分红 / 费用调整
- position    实盘账本最新持仓快照（由 ledger 重算后写入）
- nav_daily   实盘账本逐日净值（由 ledger 重算后写入）
"""
import json
import os
import sqlite3
import threading
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("WB_DB") or os.path.join(HERE, "..", "data", "workbench.db")
DB_PATH = os.path.abspath(DB_PATH)
_LOCK = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS app_config (
  id         INTEGER PRIMARY KEY CHECK (id = 1),
  init_cash  REAL    NOT NULL,
  fee_buy    REAL    NOT NULL,
  fee_sell   REAL    NOT NULL,
  top_n      INTEGER NOT NULL,
  max_single REAL    NOT NULL DEFAULT 0.10,   -- 单只上限（0~1，0 = 不限）；作用于下期计划建仓目标
  updated_at TEXT    NOT NULL
);
CREATE TABLE IF NOT EXISTS rule_version (
  name        TEXT PRIMARY KEY,
  created_at  TEXT NOT NULL,
  params_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS account (
  id         INTEGER PRIMARY KEY CHECK (id = 1),
  name       TEXT NOT NULL DEFAULT '实盘账户',
  mode       TEXT NOT NULL DEFAULT 'paper' CHECK (mode IN ('paper','manual')),
  base_cash  REAL,                       -- NULL = 跟随配置初始资金
  start_date TEXT,                       -- NULL = 从首个实盘回填期次开始
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trade_fill (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  period     TEXT NOT NULL,              -- 调仓日 YYYY-MM-DD
  plan_key   TEXT,                       -- 对应计划成交 code_side_idx；NULL 为手工补录
  code       TEXT NOT NULL,
  side       TEXT NOT NULL CHECK (side IN ('B','S')),
  trade_time TEXT NOT NULL,              -- 实际成交日 YYYY-MM-DD
  price      REAL NOT NULL,
  shares     INTEGER NOT NULL,
  amount     REAL NOT NULL,
  fee        REAL NOT NULL DEFAULT 0,
  status     TEXT NOT NULL DEFAULT 'filled' CHECK (status IN ('filled','partial','unfilled')),
  mode       TEXT NOT NULL DEFAULT 'manual' CHECK (mode IN ('paper','manual')),
  note       TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS ux_trade_fill_plan
  ON trade_fill(period, plan_key) WHERE plan_key IS NOT NULL;
CREATE TABLE IF NOT EXISTS cash_flow (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  date       TEXT NOT NULL,
  amount     REAL NOT NULL,              -- 正入负出
  kind       TEXT NOT NULL DEFAULT 'deposit' CHECK (kind IN ('deposit','withdraw','dividend','fee','adjust')),
  note       TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS position (
  code          TEXT PRIMARY KEY,
  name          TEXT,
  shares        INTEGER NOT NULL,
  avg_cost      REAL NOT NULL,           -- 含费摊入
  open_date     TEXT,
  last_buy_date TEXT,
  updated_at    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS nav_daily (
  date         TEXT PRIMARY KEY,
  total_asset  REAL NOT NULL,
  cash         REAL NOT NULL,
  market_value REAL NOT NULL,
  n_pos        INTEGER NOT NULL,
  units        REAL NOT NULL,
  nav          REAL NOT NULL,
  updated_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS job (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  kind        TEXT NOT NULL,
  status      TEXT NOT NULL,
  params_json TEXT,
  started_at  TEXT NOT NULL,
  finished_at TEXT,
  log         TEXT
);
"""


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    return con


DEFAULT_MAX_SINGLE = 0.10


def init_db():
    with _LOCK, _conn() as con:
        con.executescript(SCHEMA)
        # 旧库迁移：app_config 补 max_single 列（默认 10%）
        cols = [r[1] for r in con.execute("PRAGMA table_info(app_config)").fetchall()]
        if "max_single" not in cols:
            con.execute("ALTER TABLE app_config ADD COLUMN max_single REAL NOT NULL DEFAULT 0.10")


# ---------- 配置 ----------
def get_config():
    with _LOCK, _conn() as con:
        r = con.execute("SELECT * FROM app_config WHERE id = 1").fetchone()
    if not r:
        return None
    ms = r["max_single"] if "max_single" in r.keys() and r["max_single"] is not None else DEFAULT_MAX_SINGLE
    return {"init_cash": r["init_cash"], "fee_buy": r["fee_buy"],
            "fee_sell": r["fee_sell"], "top_n": r["top_n"],
            "max_single": float(ms), "updated_at": r["updated_at"]}


def set_config(cfg):
    ms = cfg.get("max_single", DEFAULT_MAX_SINGLE)
    ms = DEFAULT_MAX_SINGLE if ms is None else float(ms)
    with _LOCK, _conn() as con:
        con.execute(
            "INSERT INTO app_config (id, init_cash, fee_buy, fee_sell, top_n, max_single, updated_at) "
            "VALUES (1, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
            "init_cash=excluded.init_cash, fee_buy=excluded.fee_buy, fee_sell=excluded.fee_sell, "
            "top_n=excluded.top_n, max_single=excluded.max_single, updated_at=excluded.updated_at",
            (float(cfg["init_cash"]), float(cfg["fee_buy"]), float(cfg["fee_sell"]),
             int(cfg["top_n"]), ms, now()))
    return get_config()


def clear_config():
    with _LOCK, _conn() as con:
        con.execute("DELETE FROM app_config WHERE id = 1")


# ---------- 规则版本 ----------
def list_versions():
    with _LOCK, _conn() as con:
        rows = con.execute("SELECT name, created_at, params_json FROM rule_version ORDER BY created_at, name").fetchall()
    out = []
    for r in rows:
        try:
            params = json.loads(r["params_json"])
        except Exception:
            params = {}
        out.append({"name": r["name"], "at": r["created_at"], "params": params})
    return out


def add_version(params, name=""):
    with _LOCK, _conn() as con:
        if not name:
            n = 4 + con.execute("SELECT COUNT(*) FROM rule_version").fetchone()[0]
            name = "v%d" % n
            while con.execute("SELECT 1 FROM rule_version WHERE name = ?", (name,)).fetchone():
                n += 1
                name = "v%d" % n
        con.execute(
            "INSERT INTO rule_version (name, created_at, params_json) VALUES (?, ?, ?) "
            "ON CONFLICT(name) DO UPDATE SET created_at=excluded.created_at, params_json=excluded.params_json",
            (name, now(), json.dumps(params, ensure_ascii=False)))
    return name


def delete_version(name):
    with _LOCK, _conn() as con:
        con.execute("DELETE FROM rule_version WHERE name = ?", (name,))


# ---------- 账户 ----------
def get_account():
    with _LOCK, _conn() as con:
        r = con.execute("SELECT * FROM account WHERE id = 1").fetchone()
    if not r:
        return {"name": "实盘账户", "mode": "paper", "base_cash": None, "start_date": None,
                "updated_at": None}
    return {"name": r["name"], "mode": r["mode"], "base_cash": r["base_cash"],
            "start_date": r["start_date"], "updated_at": r["updated_at"]}


def set_account(mode=None, base_cash="__keep__", start_date="__keep__", name=None):
    cur = get_account()
    m = cur["mode"] if mode is None else mode
    bc = cur["base_cash"] if base_cash == "__keep__" else base_cash
    sd = cur["start_date"] if start_date == "__keep__" else start_date
    nm = cur["name"] if name is None else name
    with _LOCK, _conn() as con:
        con.execute(
            "INSERT INTO account (id, name, mode, base_cash, start_date, updated_at) "
            "VALUES (1, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
            "name=excluded.name, mode=excluded.mode, base_cash=excluded.base_cash, "
            "start_date=excluded.start_date, updated_at=excluded.updated_at",
            (nm, m, bc, sd, now()))
    return get_account()


# ---------- 实际成交（trade_fill） ----------
def _fill_dict(r):
    return {"id": r["id"], "period": r["period"], "plan_key": r["plan_key"], "code": r["code"],
            "side": r["side"], "trade_time": r["trade_time"], "price": r["price"],
            "shares": r["shares"], "amount": r["amount"], "fee": r["fee"],
            "status": r["status"], "mode": r["mode"], "note": r["note"] or "",
            "updated_at": r["updated_at"]}


def list_fills(period=None, mode="manual"):
    with _LOCK, _conn() as con:
        if period:
            rows = con.execute("SELECT * FROM trade_fill WHERE mode = ? AND period = ? ORDER BY period, id",
                               (mode, period)).fetchall()
        else:
            rows = con.execute("SELECT * FROM trade_fill WHERE mode = ? ORDER BY period, id", (mode,)).fetchall()
    return [_fill_dict(r) for r in rows]


def set_period_fills(period, fills):
    """整期替换人工回填成交（mode='manual'）。fills 已由上层校验并补全。"""
    ts = now()
    with _LOCK, _conn() as con:
        con.execute("DELETE FROM trade_fill WHERE period = ? AND mode = 'manual'", (period,))
        for f in fills or []:
            con.execute(
                "INSERT INTO trade_fill (period, plan_key, code, side, trade_time, price, shares, amount, "
                "fee, status, mode, note, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual', ?, ?, ?)",
                (period, f.get("plan_key"), f["code"], f["side"], f["trade_time"], float(f["price"]),
                 int(f["shares"]), float(f["amount"]), float(f["fee"]), f["status"],
                 f.get("note") or "", ts, ts))
    return list_fills(period)


def count_fills():
    with _LOCK, _conn() as con:
        r = con.execute("SELECT COUNT(*) AS n FROM trade_fill WHERE mode = 'manual'").fetchone()
    return r["n"]


# ---------- 出入金 ----------
def list_cash_flows():
    with _LOCK, _conn() as con:
        rows = con.execute("SELECT * FROM cash_flow ORDER BY date, id").fetchall()
    return [{"id": r["id"], "date": r["date"], "amount": r["amount"], "kind": r["kind"],
             "note": r["note"] or "", "created_at": r["created_at"]} for r in rows]


def add_cash_flow(date, amount, kind="deposit", note=""):
    with _LOCK, _conn() as con:
        cur = con.execute("INSERT INTO cash_flow (date, amount, kind, note, created_at) VALUES (?, ?, ?, ?, ?)",
                          (date, float(amount), kind, note or "", now()))
        fid = cur.lastrowid
    return [c for c in list_cash_flows() if c["id"] == fid][0]


def delete_cash_flow(fid):
    with _LOCK, _conn() as con:
        con.execute("DELETE FROM cash_flow WHERE id = ?", (int(fid),))


# ---------- 账本快照（position / nav_daily） ----------
def replace_ledger_snapshot(positions, nav_rows):
    ts = now()
    with _LOCK, _conn() as con:
        con.execute("DELETE FROM position")
        for p in positions:
            con.execute(
                "INSERT INTO position (code, name, shares, avg_cost, open_date, last_buy_date, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (p["code"], p.get("name") or "", int(p["shares"]), float(p["avg_cost"]),
                 p.get("open_date") or "", p.get("last_buy_date") or "", ts))
        con.execute("DELETE FROM nav_daily")
        for n in nav_rows:
            con.execute(
                "INSERT INTO nav_daily (date, total_asset, cash, market_value, n_pos, units, nav, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (n["date"], float(n["total"]), float(n["cash"]), float(n["mv"]), int(n["npos"]),
                 float(n["units"]), float(n["nav"]), ts))


def get_positions():
    with _LOCK, _conn() as con:
        rows = con.execute("SELECT * FROM position ORDER BY code").fetchall()
    return [{"code": r["code"], "name": r["name"], "shares": r["shares"], "avg_cost": r["avg_cost"],
             "open_date": r["open_date"], "last_buy_date": r["last_buy_date"]} for r in rows]


def get_nav_daily():
    with _LOCK, _conn() as con:
        rows = con.execute("SELECT * FROM nav_daily ORDER BY date").fetchall()
    return [{"date": r["date"], "total": r["total_asset"], "cash": r["cash"], "mv": r["market_value"],
             "npos": r["n_pos"], "units": r["units"], "nav": r["nav"]} for r in rows]


# ---------- 旧版 fill_override 迁移 ----------
def _legacy_table_exists(con):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='fill_override'").fetchone() is not None


def legacy_overrides():
    with _LOCK, _conn() as con:
        if not _legacy_table_exists(con):
            return {}
        rows = con.execute("SELECT period, key, price FROM fill_override ORDER BY period, key").fetchall()
    out = {}
    for r in rows:
        out.setdefault(r["period"], {})[r["key"]] = r["price"]
    return out


def drop_legacy_overrides():
    with _LOCK, _conn() as con:
        if _legacy_table_exists(con):
            con.execute("DROP TABLE fill_override")


# ---------- 任务 ----------
def create_job(kind, params):
    with _LOCK, _conn() as con:
        cur = con.execute(
            "INSERT INTO job (kind, status, params_json, started_at) VALUES (?, 'running', ?, ?)",
            (kind, json.dumps(params, ensure_ascii=False), now()))
        jid = cur.lastrowid
    return get_job(jid)


def update_job(jid, status, log=None, finished=False):
    with _LOCK, _conn() as con:
        if finished:
            con.execute("UPDATE job SET status = ?, log = ?, finished_at = ? WHERE id = ?",
                        (status, log, now(), jid))
        else:
            con.execute("UPDATE job SET status = ?, log = ? WHERE id = ?", (status, log, jid))


def _job_dict(r, with_log=True):
    d = {"id": r["id"], "kind": r["kind"], "status": r["status"],
         "started_at": r["started_at"], "finished_at": r["finished_at"]}
    try:
        d["params"] = json.loads(r["params_json"] or "{}")
    except Exception:
        d["params"] = {}
    if with_log:
        d["log"] = r["log"] or ""
    return d


def get_job(jid):
    with _LOCK, _conn() as con:
        r = con.execute("SELECT * FROM job WHERE id = ?", (jid,)).fetchone()
    return _job_dict(r) if r else None


def list_jobs(limit=20, with_log=False):
    with _LOCK, _conn() as con:
        rows = con.execute("SELECT * FROM job ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    return [_job_dict(r, with_log) for r in rows]


def running_job(kind=None):
    with _LOCK, _conn() as con:
        if kind:
            r = con.execute("SELECT * FROM job WHERE status = 'running' AND kind = ? ORDER BY id DESC LIMIT 1",
                            (kind,)).fetchone()
        else:
            r = con.execute("SELECT * FROM job WHERE status = 'running' ORDER BY id DESC LIMIT 1").fetchone()
    return _job_dict(r) if r else None


def last_job(kind):
    with _LOCK, _conn() as con:
        r = con.execute("SELECT * FROM job WHERE kind = ? ORDER BY id DESC LIMIT 1", (kind,)).fetchone()
    return _job_dict(r) if r else None
