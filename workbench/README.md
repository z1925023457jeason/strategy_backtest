# 策略工作台（Strategy Workbench）

把「原型页面 + 回测/选股脚本」做成一个可本地运行的 Web 项目：浏览器里看选股、交易、持仓、周期、收益，配置和规则版本落 SQLite，点一下按钮就能后台跑 `run_quarter.py` 生成下期调仓计划。

- 后端：Python 3.10+ 标准库（`http.server` + `sqlite3`），**零第三方依赖**
- 前端：原生 HTML/CSS/JS（`static/`），无构建步骤
- 数据：复用 `../results/prototype_data.json`、`../results/next_quarter.json` 与 `../run_quarter.py`

## 快速开始

```bash
cd strategy_backtest/workbench
python server.py --open          # 默认 http://127.0.0.1:8765/
```

Windows 也可以直接双击 `start.bat`。可选参数：`--host 127.0.0.1 --port 8765 --open`。

首次启动会在 `data/workbench.db` 自动建库；页面打开即从 `/api/bootstrap` 拉取回测数据。

每个交易日收盘后执行一次增量更新（行情 / 流通市值 / 刷新实盘账本），再刷新页面即可看到最新实盘净值：

```bash
cd ..
python run_daily.py              # 更新到今天收盘并刷新账本；非交易日自动跳过
python run_daily.py --install-task   # 注册 Windows 计划任务：周一至周五 15:35 自动运行
```

## 目录结构

```
workbench/
├─ server.py            # HTTP 服务 + REST API（ThreadingHTTPServer）
├─ core/
│  ├─ store.py          # SQLite：配置 / 规则版本 / 实盘账本表 / 任务
│  ├─ ledger.py         # 实盘账本重放：计划成交 + 人工回填 + 手工补录 + 现金流 → 净值 / 持仓 / 成交（延伸至回测后交易日）
│  └─ pipeline.py       # 读取回测产物、账本缓存与快照落库、后台线程执行 run_quarter.py
├─ static/
│  ├─ index.html        # 页面骨架（8 个 Tab）
│  ├─ style.css         # 样式（含口径徽标）
│  └─ app.js            # 全部前端逻辑（选股试算、账本重放、三曲线、下期计划）
├─ data/workbench.db    # 运行时生成
├─ start.bat
└─ README.md
```

## 三种口径（页面统一徽标）

| 徽标 | 含义 | 计算方式 |
|---|---|---|
| 回测 | v3 默认配置完整回测（100 万、10 只、买 0.10% / 卖 0.15%） | `prototype_data.json` 变体 N=10 原始净值 |
| 模拟盘 | 当前配置（资金 / 费率 / 持股上限）下的回测撮合 | 改资金、费率走账本重放；改持股上限切换完整重跑变体 |
| 实盘 | 实盘账本（人工回填后的真实成交） | `trade_fill` + `cash_flow` 逐日重放，按 `data/kline` 收盘价估值 |
| 计划 | 下期调仓计划，尚未成交 | `next_quarter.json` |

- 头部徽标随当前 Tab 变化；每个 Tab 的标题栏也有对应徽标。
- **实盘账本口径**：`account.start_date` 为空时从首个有回填的期次开始；期初承接模拟盘上一期持仓（按资金等比缩放）+ 剩余现金；起始期及之后各期，未回填的成交按计划价假设，回填的按实际价格 / 股数（支持部分成交）/ 未成交 / 费用覆盖；卖出超过持仓的部分忽略并记入 `warnings`。
- **交易日后延伸（实盘期）**：回测数据截止日（当前 2026-12-25）之后，账本用 `data/index.json` 的指数交易日继续延伸（`live_dates`）；回测期之后发起的账本（起始日落在延伸交易日，如 `2026-12-28`）不承接模拟盘持仓，期初全现金起步。延伸日及任意非调仓日可用「手工补录成交」（`trade_fill.plan_key` 为空）记录真实买卖，按当日 `data/kline` 收盘价估值并生成持仓快照；账本 `start_date` 可填回测期次、延伸交易日，或更晚的交易日（空仓待启动）。显式指定的待启动起始日优先于历史回填记录（账本未开始前不会因已有补录转为正式账本）。
- **空仓待启动（pending）**：`account.start_date` 设为晚于行情最后一期的交易日（如 `2027-01-04`）时，账本为空仓、全现金、无历史净值，等数据覆盖该期后自动转为正式账本；此时下期计划按全现金建仓测算（只有买入，单只受配置页「单只上限」约束，默认 10%；目标金额不足 1 手的标的进 `plan.skip` 并注明原因）。
- **现金流口径**：`deposit / withdraw / adjust` 视为出入金，按前一日净值折算份额（净值不变）；`dividend`（分红，正数）与 `fee`（费用，负数）只增减现金与净值、**不折份额**，用于把分红入账或记手续费。
- 交易页切「模拟盘 / 实盘回填」会把 `account.mode` 存到服务端；交易页、持仓页跟随该口径，周期页与收益页有独立的口径切换。
- 收益页曲线始终同时画三条：回测基准（虚线）、模拟盘、实盘账本（无回填时为空）；周期页顶部也有三口径迷你曲线，表格可切模拟盘 / 实盘，实盘行展开显示账本持仓与成交（含来源与未成交标记）。

## 页面与数据

| Tab | 说明 | 数据来源 |
|---|---|---|
| 配置 | 初始资金 / 买卖费率 / 持股上限 / 单只上限（默认 10%，0 = 不限；作用于下期计划建仓目标），改完即时重算全站指标（徽标：回测·试算） | 配置 PUT 到 SQLite；回测数据来自 `prototype_data.json` |
| 规则 | 6 组规则参数试算（含「流通市值下限 ≥ N 亿」，候选缺失市值时不剔除）、保存为新版本（v4、v5…）（徽标：回测·试算） | 版本 POST 到 SQLite；候选流通市值来自 `data/mktcap.json` |
| 选股 | 期次倒序，入选名单（含流通市值）+ 淘汰诊断（徽标：回测信号） | `prototype_data.json` |
| 交易 | 模拟盘 / 实盘回填（徽标随口径）：可改成交价、成交股数（部分成交）、标记未成交；切到实盘回填后显示「手工补录成交」「出入金 / 分红」控件；顶部「实盘账本设置」可指定账本起始期与期初资金 | `trade_fill` + `cash_flow` + `/api/ledger` + `/api/account` |
| 持仓 | 模拟盘口径显示回测持仓 + 持有理由；实盘口径显示账本持仓（成本 / 浮盈 / 权重 / 首次买入） | `prototype_data.json` / `/api/ledger` |
| 周期 | 三口径迷你曲线 + 21 期倒序分页（默认 15 条/页，可自定义），可切模拟盘 / 实盘，行展开显示持仓与成交 | `prototype_data.json` / `/api/ledger` |
| 下期计划 | 交易计划 / 当前持仓 / 入选股票 / 运行日志，可一键「运行选股」（徽标：计划·未成交）；持仓来源可选「实盘账本 / 回测账本」，默认实盘（账本未建立时回退回测）；顶部提示预演版、计划过期（决策基准落后于最新行情 / 账本变化）与资金校验（不足 1 手、合格数不足、建仓后现金占比） | `next_quarter.json` + `ledger_snapshot.json` + `run_quarter.py` |
| 收益 | 三口径曲线 + 口径切换（回测基准 / 模拟盘 / 实盘）的指标卡与分年度表 | `prototype_data.json` + `/api/ledger` |

前端启动时并行拉取 `/api/bootstrap`、`/api/config`、`/api/versions`、`/api/fills`、`/api/account`、`/api/ledger`、`/api/cashflows`；服务端配置优先于浏览器 localStorage。

## REST API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/health` | 健康检查，返回脚本目录与行情日期 |
| GET | `/api/bootstrap` | 原型数据（`prototype_data.json`，按 mtime 缓存） |
| GET | `/api/config` | 当前配置（未保存过返回 `null`） |
| PUT | `/api/config` | 保存配置 `{init_cash, fee_buy, fee_sell, top_n}` |
| DELETE | `/api/config` | 恢复默认配置 |
| GET | `/api/versions` | 规则版本列表 `[{name, at, params}]` |
| POST | `/api/versions` | 保存新版本 `{name?, params}`，不传名自动编号 |
| DELETE | `/api/versions/<name>` | 删除版本 |
| GET | `/api/fills` | 实盘回填成交 `{fills: [...], overrides: {period: {key: price}}}`（`overrides` 为兼容旧格式） |
| PUT | `/api/fills` | 整期替换人工回填 `{period, fills: [{plan_key?, code, side, price, shares, status, fee?, trade_time?, note?}]}`；也兼容旧 `{period, overrides}`。`plan_key` 留空 = 手工补录（可落在任意交易日、非调仓日）；`status=partial` 时 `shares` 为实际成交股数；`unfilled` 强制 `shares=0` |
| GET | `/api/ledger` | 实盘账本：`dates/nav/total/cash/npos`、`nav_aligned`（对齐全部交易日，起始日前为 null）、`live_dates`（回测截止日之后的实盘交易日）、`base_n`（回测交易日数）、`positions`、`trades_by_period`、`holdings_by_period`、`summary`、`warnings` |
| GET | `/api/account` | 账户、当前口径与下期调仓日 `{account: {mode, base_cash, start_date}, next_trade_date}` |
| PUT | `/api/account` | 更新 `{mode?: paper|manual, base_cash?: number|null, start_date?: YYYY-MM-DD|null}`（`base_cash` 为空跟随配置初始资金；`start_date` 为空取首个回填期次，可填回测期次、行情已覆盖的交易日，或晚于行情最后一期的交易日——按交易日历校验——表示空仓待启动） |
| GET | `/api/cashflows` | 出入金列表 |
| POST | `/api/cashflows` | 新增出入金 `{date, amount, kind?, note?}`（`kind`: deposit/withdraw/dividend/fee/adjust，正入负出） |
| DELETE | `/api/cashflows/<id>` | 删除出入金 |
| GET | `/api/next-quarter` | 下期计划 + 最近一次任务，附 `ledger_exists` / `ledger_pending` / `ledger_start` / `ledger_cash` / `preferred_source`（ledger|backtest）/ `stale` 与 `stale_reason`（计划落后于实盘账本或行情：`asof < market_date`）/ `data_stale` / `preview` / `market_date`（本地指数最新交易日）/ `final_asof`（调仓日前一交易日，正式信号日） |
| POST | `/api/run-quarter` | 启动后台选股任务 `{offline: true, date?, asof?, source?: auto|ledger|backtest}`，返回 202 + job；已有任务运行时 409 |
| GET | `/api/jobs` | 最近 20 个任务 |
| GET | `/api/jobs/<id>` | 任务状态与完整日志 |

## 脚本管线（与现有脚本的关系）

```
01_universe.py → 02_fin.py / 02b_income.py / 03_div.py → 04_pool.py → 05_kline.py
        ↓
06_backtest.py（原版）    11_opt.py（改进版引擎）→ 12_regression.py
        ↓
13_proto_data.py → results/prototype_data.json ──→ 工作台「配置/规则/选股/交易/持仓/周期/收益」
16_mktcap.py     → data/mktcap.json（流通市值）──→ 规则试算 min_mcap / 下期计划选股 min_mcap
run_quarter.py   → results/next_quarter.json   ──→ 工作台「下期计划」
run_daily.py     → data/index.json、data/kline、data/mktcap.json、账本快照 ──→ 每交易日增量更新
trade_cal.py     → data/trade_cal.json（交易日历，选股 / 工作台 / 每日更新共用）
```

「运行选股」按钮会在后台线程执行：

```bash
python ../run_quarter.py --offline --source ledger --ledger results/ledger_snapshot.json   # 实盘持仓口径
python ../run_quarter.py --offline --source backtest                                     # 回测持仓口径
python ../run_quarter.py                                                                  # 勾选「联网更新数据」：先抓财报/分红/行情
```

**下期计划的持仓来源（`--source`）**

- `ledger`：持仓与现金取实盘账本（工作台在启动任务前写出 `results/ledger_snapshot.json`：账本最新持仓、现金、截止日、配置与内容指纹 `sig`）。回填成交、未成交、出入金、账本起始期与期初资金都会体现；持股上限 `N` 与缓冲随账本配置（`top_n`）同步，单只上限仍为 10%。账本处于空仓待启动时快照为 `pending=true`、持仓为空、现金=期初资金，计划只含买入（目标金额不足 1 手的标的记入 `plan.skip`）。
- `backtest`：持仓与现金取回测账本 `results/improved_trades.csv` / `improved_equity.csv`，`N=10`。
- `auto`（直接跑脚本时的默认）：存在可用的 `ledger_snapshot.json` 用实盘，否则回退回测；`ledger` 快照不可用时同样回退并打印提示。
- 计划输出（`next_quarter.json`）带 `source / source_sig / source_start / source_end`，另有 `asof / preview`（数据基准日与是否预演）和 `fund`（资金校验：`buy_amount / est_cash / cash_ratio / min_capital / warnings` 等）。工作台对比 `source_sig` 与当前账本指纹、并对比 `asof` 与本地指数最新交易日，账本或行情变了会在下期计划页提示「建议重新运行选股」。
- **正式版与预演版**：`preview=true` 表示决策基准日尚未到调仓日前一交易日（或候选池行情未全部更新到该日）。正式版需在调仓日前一交易日（如 `2027-01-04` 调仓对应 `2026-12-31`）收盘后、行情源补齐后重跑，并**勾选「联网更新数据」**（离线模式只读本地 K 线，候选池行情可能仍停留在旧日期；`run_quarter.py` 以池内股票最新日期的众数为实际数据日，落后时自动回退并提示）。

任务记录写入 `job` 表（`params_json` 含 `source`），日志在页面「最近一次运行日志」里查看。任务互斥：已有任务运行时再点会返回 409 并接着轮询原任务。

## 交易日历与每日更新

- **交易日历**：`../data/trade_cal.json` 存各年度「周一至周五休市日」（来自上交所年度休市安排公告），`../trade_cal.py` 提供 `is_trading_day / prev_trading_day / next_trading_day / first_trading_day / quarter_first_days / next_quarter_date`。`run_quarter.py`（调仓日计算）、`workbench`（`start_date` 校验、账本交易日判断）与 `run_daily.py` 共用同一份日历；未收录年份回退到固定节假日近似规则并在 stderr 提示一次。
  - `python ../trade_cal.py` 查看各年交易日与季度调仓日；`python ../trade_cal.py --check` 用 `data/index.json` 的实际指数交易日校验（当前 1269 天 0 差异）。
- **每日增量更新** `../run_daily.py`（每个交易日 15:35 运行）：非交易日直接跳过 → 增量更新指数日线（沪深 300 / 中证全指 / 中证红利 / 上证指数）→ 更新关注股票 K 线（下期计划持仓/入选/picks/plan、工作台账本持仓；`--all-pool` 更新历史红利池全部）→ 抓流通市值 `data/mktcap.json`（`--no-mktcap` 跳过）→ 刷新实盘账本（延伸至最新交易日，写 `position` / `nav_daily` 快照，并更新 `workbench/data/.data_ver` 让长驻服务失效缓存）。运行记录写入 `job` 表（`kind='run_daily'`），日志在 `results/daily.log`。
  - 常用参数：`--date YYYY-MM-DD` 补跑指定日、`--force` 非交易日强制执行、`--all-pool`、`--no-mktcap`。
  - 注册计划任务：`python ../run_daily.py --install-task [--at 15:35]`（生成 `workbench/daily_task.bat` 并 `schtasks /Create /TN StrategyDailyUpdate`）；`--task-status` 查看、`--remove-task` 删除。若当前终端无法调用 `schtasks`，可手动执行生成的 bat 或到任务计划程序里添加。
- **流通市值**：`python ../16_mktcap.py` 用腾讯行情批量抓取全池流通市值/总市值写入 `data/mktcap.json`；`--enrich-only` 只把已有市值回填进 `results/prototype_data.json`（候选记录第 17 项，前端 `C.mcap`）；`13_proto_data.py` 会把市值带进 candidates 与 `meta.mktcap_as_of`。`run_quarter.py --min-mcap N` / 规则页「流通市值下限 ≥ N 亿」在选股时剔除市值不足的候选（缺失市值不剔除），仅作用于试算与下期选股，不改回测基准。

## 数据库表

`data/workbench.db`（SQLite，WAL）：

- `app_config`：单行配置（初始资金、费率、持股上限、更新时间）
- `rule_version`：规则版本（name、created_at、params_json）
- `account`：单行账户（mode=paper/manual、base_cash、start_date）
- `trade_fill`：实际成交（period、plan_key、code、side、trade_time、price、shares、amount、fee、status=filled/partial/unfilled、mode=manual、note）
- `cash_flow`：出入金 / 分红 / 费用调整（date、amount、kind、note）
- `position`：实盘账本最新持仓快照（ledger 重算后写入）
- `nav_daily`：实盘账本逐日净值（date、total_asset、cash、market_value、n_pos、units、nav）
- `job`：选股任务（kind、status、params_json、started_at、finished_at、log）

字段口径与 `docs/field_design.md` 一致。旧版 `fill_override` 表在服务启动时自动迁移到 `trade_fill`（`mode='manual'`、`note='旧版回填迁移'`）后删除，迁移幂等。

## 定时任务（可选）

选股脚本本身是幂等的，可以在调仓日前后用 Windows 计划任务自动跑；每日行情与账本刷新由 `run_daily.py --install-task` 注册（任务名 `StrategyDailyUpdate`，周一至周五 15:35，脚本内部再按交易日历判断是否跳过）。

```bat
rem 每日增量更新（推荐，自动生成 workbench\daily_task.bat 并注册）
cd /d C:\Users\17636\WorkBuddy\2026-12-28-15-21-50\strategy_backtest
python run_daily.py --install-task

rem 或手动注册季度调仓扫描
schtasks /Create /SC WEEKLY /D MON,TUE,WED,THU,FRI /TN "StrategyWorkbench-Quarter" ^
  /TR "cmd /c cd /d C:\Users\17636\WorkBuddy\2026-12-28-15-21-50\strategy_backtest && python run_quarter.py >> results\run_quarter.log 2>&1" ^
  /ST 15:35
```

或直接调 API（服务需常驻）：

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8765/api/run-quarter -ContentType application/json -Body '{"offline":false}'
```

## 常见问题

- **页面提示「无法连接后端」**：确认是从 `http://127.0.0.1:8765/` 打开，而不是双击 `static/index.html`。
- **端口被占用**：`python server.py --port 9000 --open`。
- **「暂无计划数据」**：`results/next_quarter.json` 不存在，点「运行选股」生成即可。
- **下期计划显示「实盘账本尚未建立」**：账本需要至少一笔回填成交，或在「交易 → 实盘账本设置」里指定起始期（可选回测期次，期初承接上一期模拟盘持仓 + 剩余现金；也可选下期调仓日「空仓起步」，全现金从下期开始建账）；建立后重新「运行选股」即切到实盘持仓口径。
- **数据过期**：先跑 `python run_daily.py`（每日增量）或按 `01 → 05` 更新行情/财务后重建 `prototype_data.json`（`13_proto_data.py` + `16_mktcap.py --enrich-only`）；工作台会按文件 mtime 自动重载，账本缓存按 `data/.data_ver` 与 `data/index.json` mtime 失效。
- **实盘延伸期没有历史周期/收益曲线**：回测截止日之后的交易日会延伸进账本（`live_dates`），但季度周期表只展示完整回测季度；等下一个调仓日之后才有完整实盘季度。收益页三曲线与周期迷你图已包含延伸日。
- **想恢复初始状态**：停掉服务后删除 `data/workbench.db*` 即可（仅清配置、版本、回填、任务记录，不动回测数据）。
