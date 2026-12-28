# -*- coding: utf-8 -*-
"""策略工作台后端：标准库 HTTP 服务 + SQLite，零第三方依赖。

用法：
    python server.py                # 默认 http://127.0.0.1:8765
    python server.py --port 9000 --open
"""
import argparse
import datetime
import json
import os
import re
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, unquote

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from core import pipeline, store  # noqa: E402

STATIC_DIR = os.path.join(HERE, "static")
MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
        ".js": "application/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
        ".svg": "image/svg+xml", ".png": "image/png", ".ico": "image/x-icon"}


class ApiError(Exception):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.message = message
        self.code = code


class Handler(BaseHTTPRequestHandler):
    server_version = "StrategyWorkbench/1.0"
    protocol_version = "HTTP/1.1"

    # ---------- 基础响应 ----------
    def _send(self, code, body, ctype="application/json; charset=utf-8", cache="no-store"):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False, separators=(",", ":")))

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {}
        if n > 2 * 1024 * 1024:
            raise ApiError("请求体过大", 413)
        raw = self.rfile.read(n)
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ApiError("请求体不是合法 JSON")
        if not isinstance(data, dict):
            raise ApiError("请求体必须是 JSON 对象")
        return data

    def _static(self, rel):
        rel = rel.lstrip("/")
        if rel in ("", "/"):
            rel = "index.html"
        path = os.path.abspath(os.path.join(STATIC_DIR, rel))
        if not path.startswith(STATIC_DIR + os.sep) or not os.path.isfile(path):
            return self._send(404, "Not Found", "text/plain; charset=utf-8")
        ext = os.path.splitext(path)[1].lower()
        with open(path, "rb") as f:
            data = f.read()
        self._send(200, data, MIME.get(ext, "application/octet-stream"), cache="no-cache")

    # ---------- 路由 ----------
    def _dispatch(self, method):
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        try:
            if method == "GET":
                if path in ("/", "/index.html"):
                    return self._static("index.html")
                if path.startswith("/static/"):
                    return self._static(path[len("/static/"):])
                if path == "/favicon.ico":
                    return self._send(204, b"", "image/x-icon")
                if path == "/api/health":
                    return self._json({"ok": True, "sb_dir": pipeline.SB_DIR,
                                       "data_as_of": pipeline.load_bootstrap()["meta"]["data_as_of"]})
                if path == "/api/bootstrap":
                    return self._json(pipeline.load_bootstrap())
                if path == "/api/config":
                    return self._json({"config": store.get_config()})
                if path == "/api/versions":
                    return self._json({"versions": store.list_versions()})
                if path == "/api/fills":
                    return self._json(self._fills_payload())
                if path == "/api/ledger":
                    return self._json(pipeline.get_ledger())
                if path == "/api/account":
                    return self._json({"account": store.get_account(),
                                       "next_trade_date": pipeline.next_trade_date()})
                if path == "/api/cashflows":
                    return self._json({"cash_flows": store.list_cash_flows()})
                if path == "/api/next-quarter":
                    d = pipeline.next_quarter()
                    d["job"] = store.last_job("run_quarter")
                    return self._json(d)
                if path == "/api/jobs":
                    return self._json({"jobs": store.list_jobs(20, with_log=False),
                                       "running": store.running_job()})
                m = re.fullmatch(r"/api/jobs/(\d+)", path)
                if m:
                    job = store.get_job(int(m.group(1)))
                    if not job:
                        raise ApiError("任务不存在", 404)
                    return self._json({"job": job})
                raise ApiError("接口不存在", 404)

            if method == "PUT":
                if path == "/api/config":
                    return self._put_config()
                if path == "/api/fills":
                    return self._put_fills()
                if path == "/api/account":
                    return self._put_account()
                raise ApiError("接口不存在", 404)

            if method == "POST":
                if path == "/api/versions":
                    return self._post_version()
                if path == "/api/run-quarter":
                    return self._post_run_quarter()
                if path == "/api/cashflows":
                    return self._post_cashflow()
                raise ApiError("接口不存在", 404)

            if method == "DELETE":
                if path == "/api/config":
                    store.clear_config()
                    return self._json({"ok": True, "config": None})
                m = re.fullmatch(r"/api/versions/([^/]+)", path)
                if m:
                    store.delete_version(m.group(1))
                    return self._json({"ok": True, "versions": store.list_versions()})
                m = re.fullmatch(r"/api/cashflows/(\d+)", path)
                if m:
                    store.delete_cash_flow(int(m.group(1)))
                    return self._json({"ok": True, "cash_flows": store.list_cash_flows()})
                raise ApiError("接口不存在", 404)

            raise ApiError("不支持的请求方法", 405)
        except ApiError as e:
            self._json({"error": e.message}, e.code)
        except Exception as e:  # noqa: BLE001
            self._json({"error": "服务器内部错误：%s" % e}, 500)

    def do_GET(self):
        self._dispatch("GET")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_POST(self):
        self._dispatch("POST")

    def do_DELETE(self):
        self._dispatch("DELETE")

    # ---------- 业务接口 ----------
    def _put_config(self):
        b = self._body()
        try:
            init_cash = float(b.get("init_cash"))
            fee_buy = float(b.get("fee_buy"))
            fee_sell = float(b.get("fee_sell"))
            top_n = int(b.get("top_n"))
        except (TypeError, ValueError):
            raise ApiError("配置字段不完整或格式错误")
        if not (init_cash > 0 and init_cash <= 1e12):
            raise ApiError("初始资金必须大于 0")
        if not (0 <= fee_buy <= 0.05 and 0 <= fee_sell <= 0.05):
            raise ApiError("费率需在 0%~5% 之间")
        if top_n not in pipeline.VARIANT_LIST:
            raise ApiError("持股上限仅支持 %s" % pipeline.VARIANT_LIST)
        # 单只上限：0~1（0 = 不限）；未传时沿用已保存值，默认 10%
        cur = pipeline.effective_config()
        raw_ms = b.get("max_single", cur.get("max_single", store.DEFAULT_MAX_SINGLE))
        try:
            max_single = float(raw_ms)
        except (TypeError, ValueError):
            raise ApiError("单只上限格式错误")
        if not (0 <= max_single <= 1):
            raise ApiError("单只上限需在 0%~100% 之间（0 = 不限）")
        cfg = store.set_config({"init_cash": init_cash, "fee_buy": fee_buy,
                                "fee_sell": fee_sell, "top_n": top_n,
                                "max_single": max_single})
        self._json({"config": cfg})

    def _fills_payload(self):
        fills = store.list_fills()
        ov = {}
        for f in fills:
            if f.get("plan_key"):
                ov.setdefault(f["period"], {})[f["plan_key"]] = f["price"]
        return {"fills": fills, "overrides": ov}

    def _put_fills(self):
        b = self._body()
        period = str(b.get("period") or "")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", period):
            raise ApiError("period 格式应为 YYYY-MM-DD")
        cfg = pipeline.effective_config()
        raw = b.get("fills")
        if raw is None and b.get("overrides") is not None:
            ov = b.get("overrides") or {}
            if not isinstance(ov, dict):
                raise ApiError("overrides 必须是对象")
            clean_ov = {}
            for k, v in ov.items():
                try:
                    p = float(v)
                except (TypeError, ValueError):
                    raise ApiError("成交价必须是数字")
                if not (p > 0):
                    raise ApiError("成交价必须大于 0")
                clean_ov[str(k)] = p
            clean = pipeline.fills_from_overrides(period, clean_ov)
        else:
            if not isinstance(raw, list):
                raise ApiError("fills 必须是数组")
            clean = []
            seen = set()
            for it in raw:
                if not isinstance(it, dict):
                    raise ApiError("fills 的每一项必须是对象")
                code = str(it.get("code") or "").strip()
                if not re.fullmatch(r"\d{6}", code):
                    raise ApiError("code 应为 6 位股票代码")
                side = str(it.get("side") or "").upper()
                if side not in ("B", "S"):
                    raise ApiError("side 只能是 B 或 S")
                status = str(it.get("status") or "filled")
                if status not in ("filled", "partial", "unfilled"):
                    raise ApiError("status 只能是 filled / partial / unfilled")
                try:
                    price = float(it.get("price"))
                    shares = int(it.get("shares") or 0)
                except (TypeError, ValueError):
                    raise ApiError("price / shares 格式错误")
                if not (price > 0):
                    raise ApiError("成交价必须大于 0")
                if status == "unfilled":
                    shares = 0
                elif shares <= 0:
                    raise ApiError("已成交 / 部分成交的股数必须大于 0")
                fee = it.get("fee")
                if fee is None or fee == "":
                    fee = price * shares * (cfg["fee_buy"] if side == "B" else cfg["fee_sell"])
                try:
                    fee = float(fee)
                except (TypeError, ValueError):
                    raise ApiError("fee 必须是数字")
                if fee < 0:
                    raise ApiError("fee 不能为负")
                key = it.get("plan_key")
                if key in (None, ""):
                    key = it.get("key")
                key = str(key) if key not in (None, "") else None
                if key:
                    if key in seen:
                        raise ApiError("同一期 plan_key 不能重复：%s" % key)
                    seen.add(key)
                tt = str(it.get("trade_time") or period)
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", tt):
                    raise ApiError("trade_time 格式应为 YYYY-MM-DD")
                clean.append({"plan_key": key, "code": code, "side": side, "trade_time": tt,
                              "price": round(price, 4), "shares": shares,
                              "amount": round(price * shares, 2), "fee": round(fee, 2),
                              "status": status, "note": str(it.get("note") or "")[:200]})
        store.set_period_fills(period, clean)
        out = self._fills_payload()
        out["ok"] = True
        self._json(out)

    def _put_account(self):
        b = self._body()
        kw = {}
        if "mode" in b:
            if b["mode"] not in ("paper", "manual"):
                raise ApiError("mode 只能是 paper 或 manual")
            kw["mode"] = b["mode"]
        if "base_cash" in b:
            v = b["base_cash"]
            if v in (None, ""):
                kw["base_cash"] = None
            else:
                try:
                    v = float(v)
                except (TypeError, ValueError):
                    raise ApiError("base_cash 必须是数字")
                if not (v > 0):
                    raise ApiError("base_cash 必须大于 0")
                kw["base_cash"] = v
        if "start_date" in b:
            v = b["start_date"]
            if v in (None, ""):
                kw["start_date"] = None
            elif not re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(v)):
                raise ApiError("start_date 格式应为 YYYY-MM-DD")
            else:
                s = str(v)
                try:
                    dd = datetime.date.fromisoformat(s)
                except ValueError:
                    raise ApiError("start_date 不是合法日期")
                periods = [p["d"] for p in pipeline.load_bootstrap()["periods"]]
                if s not in periods:
                    # 允许晚于回测最后一期的交易日：空仓待启动（等数据覆盖该期后转为正式账本）
                    if not (periods and s > periods[-1] and pipeline.is_trading_day(dd)):
                        raise ApiError("start_date 需为回测期次之一，或晚于最后一期的交易日（空仓待启动）")
                kw["start_date"] = s
        if not kw:
            raise ApiError("没有可更新的字段（mode / base_cash / start_date）")
        acct = store.set_account(**kw)
        self._json({"ok": True, "account": acct})

    def _post_cashflow(self):
        b = self._body()
        date = str(b.get("date") or "")
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
            raise ApiError("date 格式应为 YYYY-MM-DD")
        try:
            amount = float(b.get("amount"))
        except (TypeError, ValueError):
            raise ApiError("amount 必须是数字")
        if amount == 0:
            raise ApiError("amount 不能为 0")
        kind = str(b.get("kind") or ("deposit" if amount > 0 else "withdraw"))
        if kind not in ("deposit", "withdraw", "dividend", "fee", "adjust"):
            raise ApiError("kind 只能是 deposit / withdraw / dividend / fee / adjust")
        row = store.add_cash_flow(date, amount, kind, str(b.get("note") or "")[:200])
        self._json({"ok": True, "cash_flow": row, "cash_flows": store.list_cash_flows()})

    def _post_version(self):
        b = self._body()
        params = b.get("params")
        if not isinstance(params, dict):
            raise ApiError("params 必须是对象")
        name = str(b.get("name") or "").strip()
        if name and not re.fullmatch(r"[A-Za-z0-9_\-]{1,16}", name):
            raise ApiError("版本名仅支持字母、数字、下划线和短横线（1~16 位）")
        name = store.add_version(params, name)
        self._json({"ok": True, "name": name, "versions": store.list_versions()})

    def _post_run_quarter(self):
        b = self._body()
        date = str(b.get("date") or "").strip()
        asof = str(b.get("asof") or "").strip()
        for lab, v in (("date", date), ("asof", asof)):
            if v and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
                raise ApiError("%s 格式应为 YYYY-MM-DD" % lab)
        offline = bool(b.get("offline", True))
        source = str(b.get("source") or "auto").strip().lower()
        if source not in ("auto", "ledger", "backtest"):
            raise ApiError("source 只能是 auto / ledger / backtest")
        job, running = pipeline.start_quarter_job(offline=offline, date=date, asof=asof, source=source)
        if job is None:
            return self._json({"error": "已有选股任务在运行中", "job": running}, 409)
        self._json({"job": job}, 202)

    def log_message(self, fmt, *args):
        sys.stdout.write("[%s] %s\n" % (time.strftime("%H:%M:%S"), fmt % args))
        sys.stdout.flush()


def main():
    ap = argparse.ArgumentParser(description="策略工作台后端")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", action="store_true", help="启动后自动打开浏览器")
    args = ap.parse_args()

    store.init_db()
    try:
        n = pipeline.migrate_legacy_overrides()
        if n:
            print("已把旧表 fill_override 的 %d 条回填迁移到 trade_fill" % n)
    except Exception as e:  # noqa: BLE001
        print("⚠ 旧回填迁移失败：%s" % e)
    if not os.path.exists(os.path.join(pipeline.RES_DIR, "prototype_data.json")):
        print("⚠ 未找到 results/prototype_data.json，请先运行 13_proto_data.py")
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    srv.daemon_threads = True
    url = "http://%s:%d/" % (args.host, args.port)
    print("=" * 60)
    print("策略工作台已启动")
    print("  地址    : %s" % url)
    print("  脚本目录: %s" % pipeline.SB_DIR)
    print("  数据库  : %s" % store.DB_PATH)
    print("  按 Ctrl+C 停止")
    print("=" * 60)
    if args.open:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")
        srv.server_close()


if __name__ == "__main__":
    main()
