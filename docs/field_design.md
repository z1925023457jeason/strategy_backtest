# 策略工作台 · 字段设计（v0.1）

目标：把「回测引擎」变成「可写入的账本 + 可配置的规则」，支持后续接实盘回填。
数据库建议 SQLite（本地单机，零运维），语法可直接迁 PostgreSQL（TEXT→date、REAL→numeric）。

## 0. 设计前提（先定口径，再定字段）

| 口径 | 决定 |
|---|---|
| 决策 vs 执行 | `signal_date`（前一交易日收盘）出信号，`trade_date`（调仓日开盘）执行，两个日期分开存 |
| 计划 vs 实际 | `trade_plan`（系统算出来的应该买什么）与 `trade_fill`（实际成交）分表，偏差可量化 |
| 规则版本 | 每期名单绑定 `rule_version_id`，改参数=新版本，历史期次不回溯改写 |
| 数据时点 | 所有计算只读 `notice_date ≤ signal_date` 的财报、`ex_date ≤ signal_date` 的分红 |
| 复权 | 信号与 PE 用前复权（`close*adj`），成交/成本/市值用原始价 |
| 净值 | 份额法（units），出入金不改变 nav；初始资金固定 |

## 1. 表清单（15 张）

| 组 | 表 | 作用 |
|---|---|---|
| 账户与规则 | `account` | 账户、模式（paper/manual）、费率 |
| | `rule_version` | 规则版本快照、参数 JSON、diff |
| | `rule_param` | 参数元数据（表单渲染 + 校验范围） |
| 数据 | `security` | 股票基础信息（板块、上市日、ST） |
| | `daily_bar` | 日线 + 复权因子 + 涨跌停/停牌标记 |
| | `fin_report` | 业绩报表 + 扣非净利润 |
| | `dividend` | 分红送配 |
| | `benchmark` | 基准指数与红利池等权序列 |
| 信号 | `rebalance_period` | 调仓期次（调仓日、所用版本、报告期、统计数） |
| | `signal_candidate` | 每期每只候选的全部指标 + 淘汰原因 + 是否入选 |
| 交易 | `trade_plan` | 交易计划（买卖清单） |
| | `trade_fill` | 实际成交（模拟撮合或人工回填） |
| | `position` | 当前持仓（份额、成本、首次买入期次） |
| | `cash_flow` | 出入金与分红现金流 |
| 估值 | `nav_daily` | 每日总资产、现金、市值、份额、净值 |

## 2. DDL

```sql
-- ========== 账户与规则 ==========
CREATE TABLE account (
  id              INTEGER PRIMARY KEY,
  name            TEXT NOT NULL,
  mode            TEXT NOT NULL CHECK(mode IN ('paper','manual')),
  init_cash       REAL NOT NULL,
  start_date      TEXT NOT NULL,
  rule_version_id INTEGER,
  fee_buy         REAL DEFAULT 0.0010,
  fee_sell        REAL DEFAULT 0.0015
);

CREATE TABLE rule_version (
  id          INTEGER PRIMARY KEY,
  name        TEXT NOT NULL,           -- 如 v3
  created_at  TEXT NOT NULL,
  parent_id   INTEGER,
  status      TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','active','archived')),
  params_json TEXT NOT NULL,           -- 全部可调参数，结构见 §4
  diff_json   TEXT,                    -- 与 parent 的差异
  note        TEXT
);

CREATE TABLE rule_param (
  key       TEXT PRIMARY KEY,          -- 与 params_json 的键一致
  label     TEXT NOT NULL,
  grp       TEXT NOT NULL,             -- 分组：分红/质量/成长/权重/组合/开关
  unit      TEXT,
  type      TEXT NOT NULL CHECK(type IN ('num','int','bool','enum')),
  min_v     REAL, max_v REAL,
  default_v TEXT,
  hint      TEXT
);

-- ========== 数据 ==========
CREATE TABLE security (
  code     TEXT PRIMARY KEY,           -- 6 位，如 002088
  name     TEXT NOT NULL,
  exchange TEXT,                       -- SH/SZ/BJ
  board    TEXT,                       -- main/gem/star/bse
  list_date TEXT,
  is_st    INTEGER DEFAULT 0,
  updated_at TEXT
);

CREATE TABLE daily_bar (
  code TEXT NOT NULL, date TEXT NOT NULL,
  open REAL, high REAL, low REAL, close REAL, pre_close REAL,
  vol REAL, amount REAL,
  adj REAL DEFAULT 1,                  -- 复权因子，qfq = close * adj
  limit_up INTEGER DEFAULT 0, limit_down INTEGER DEFAULT 0, suspended INTEGER DEFAULT 0,
  PRIMARY KEY(code, date)
);

CREATE TABLE fin_report (
  code TEXT NOT NULL, report_date TEXT NOT NULL,
  notice_date TEXT NOT NULL,
  eps REAL, deduct_eps REAL, roe_wa REAL,
  ystz REAL, sjltz REAL,               -- 营收同比 / 归母净利同比
  revenue REAL, net_profit REAL, deduct_net_profit REAL,
  kf_ratio REAL,                       -- 扣非/归母，缺失时由净利字段补算
  PRIMARY KEY(code, report_date)
);
CREATE INDEX idx_fin_notice ON fin_report(notice_date);

CREATE TABLE dividend (
  code TEXT NOT NULL, report_date TEXT NOT NULL,
  ex_date TEXT,
  cash_per_share REAL,                 -- 每股税前现金分红（元）
  progress TEXT,
  PRIMARY KEY(code, report_date)
);

CREATE TABLE benchmark (
  date TEXT NOT NULL, code TEXT NOT NULL,   -- hs300/zzqz/zzhl/pool_eq
  close REAL, PRIMARY KEY(date, code)
);

-- ========== 信号 ==========
CREATE TABLE rebalance_period (
  id              INTEGER PRIMARY KEY,
  trade_date      TEXT NOT NULL UNIQUE,     -- 调仓/成交日（每季首个交易日）
  signal_date     TEXT NOT NULL,            -- 决策基准日 = 前一交易日
  rule_version_id INTEGER NOT NULL,
  report_period   TEXT,                     -- 使用的报告期，如 2026-09-30
  win_start TEXT, win_end TEXT,             -- 分红三年窗口（完整年度）
  n_pool INTEGER, n_qualified INTEGER, n_chosen INTEGER,
  status          TEXT DEFAULT 'planned' CHECK(status IN ('planned','executed','closed')),
  created_at      TEXT
);

CREATE TABLE signal_candidate (
  period_id   INTEGER NOT NULL,
  code        TEXT NOT NULL,
  name        TEXT, ind TEXT,
  base_price  REAL,                    -- signal_date 收盘（原始价）
  pe REAL, peg REAL, dy REAL, payout REAL, deds REAL, roe REAL, ystz REAL, g REAL,
  score       REAL, rank INTEGER,
  passed      INTEGER DEFAULT 0,       -- 1 = 通过全部硬条件
  reject_stage TEXT,                   -- data / hard / rank / live
  reject_code  TEXT,                   -- 枚举见 §5
  chosen      INTEGER DEFAULT 0,       -- 1 = 进入前 N 名
  not_bought  TEXT,                    -- 入选未买：limit_up/suspended/ind_cap/no_cash
  PRIMARY KEY(period_id, code)
);

-- ========== 交易 ==========
CREATE TABLE trade_plan (
  id            INTEGER PRIMARY KEY,
  period_id     INTEGER NOT NULL,
  code          TEXT NOT NULL,
  side          TEXT NOT NULL CHECK(side IN ('B','S')),
  target_weight REAL, target_shares INTEGER,
  ref_price     REAL,                  -- 计划参考价（调仓日开盘 / 最近可用价）
  est_amount    REAL,
  reason        TEXT,                  -- enter/exit/buffer_out/trim/rebalance/hold
  status        TEXT DEFAULT 'pending',
  created_at    TEXT
);

CREATE TABLE trade_fill (
  id         INTEGER PRIMARY KEY,
  plan_id    INTEGER,                  -- 可为空：手工补录无计划成交
  period_id  INTEGER,
  code       TEXT NOT NULL,
  side       TEXT NOT NULL CHECK(side IN ('B','S')),
  trade_time TEXT NOT NULL,            -- 真实成交时刻
  price REAL NOT NULL, shares INTEGER NOT NULL, amount REAL NOT NULL,
  fee        REAL DEFAULT 0,
  mode       TEXT NOT NULL DEFAULT 'paper' CHECK(mode IN ('paper','manual')),
  note       TEXT
);

CREATE TABLE position (
  code            TEXT PRIMARY KEY,
  shares          INTEGER NOT NULL,
  avg_cost        REAL NOT NULL,       -- 含费摊入
  open_date       TEXT,
  last_buy_date   TEXT,
  first_period_id INTEGER,
  updated_at      TEXT
);

CREATE TABLE cash_flow (
  id     INTEGER PRIMARY KEY,
  date   TEXT NOT NULL,
  amount REAL NOT NULL,                -- 正入负出
  kind   TEXT NOT NULL,                -- deposit/withdraw/dividend/fee
  note   TEXT
);

CREATE TABLE nav_daily (
  date TEXT PRIMARY KEY,
  total_asset REAL NOT NULL, cash REAL NOT NULL, market_value REAL NOT NULL,
  n_pos INTEGER, units REAL NOT NULL, nav REAL NOT NULL
);
```

## 3. 关键约束与计算口径

1. **版本不可变**：`rebalance_period.rule_version_id` 生成后不改；改参数产生新版本，新版本只作用于之后的期次。想补算历史，复制出一个新版本并重算对应期次（旧期次归档）。
2. **期次幂等**：`(trade_date)` 唯一；重算先删该期 `signal_candidate` 与未成交的 `trade_plan`，已成交记录不动。
3. **成本法**：移动加权平均。买入 `avg_cost = (shares*avg_cost + 成交额 + 费用) / (shares + 新增)`；卖出不改 `avg_cost`，已实现盈亏另算。
4. **净值**：`units` 初始 = `init_cash / 1.0`；`nav = total_asset / units`。入金 `units += amount / nav_prev`，出金同理，出入金当天 nav 不变。
5. **整手与负现金**：买入按 100 股向下取整；成交后 `cash >= 0` 校验，不足则该笔 `plan.status='skipped'`。
6. **计划偏差**：`slippage = fill.price / plan.ref_price - 1`，按买入卖出分别统计，用于衡量实盘摩擦。
7. **PIT 查询**：`fin_report` 一律 `notice_date <= :signal_date` 且 `report_date <= :signal_date`；分红 `ex_date <= :signal_date`；日线 `date <= :signal_date`。不做「取最新一期」的裸查询，避免前视。
8. **涨跌停/停牌**：以 `daily_bar.limit_up/limit_down/suspended` 为准，卖出顺延到下个可交易日，买入顺延/放弃并记 `not_bought`。

## 4. rule_version.params_json 结构

```json
{
  "freq": "Q",
  "dy_min": 2.5,
  "payout_min": 0.30,
  "payout_max": 1.00,
  "pe_max": 25,
  "roe_min": 3,
  "ded_share_min": 0.80,
  "ystz_min": 5,
  "g_cap": 100,
  "peg_min": 0.20,
  "peg_max": 1.50,
  "weights": {"peg": 0.40, "dy": 0.30, "roe": 0.30},
  "top_n": 10,
  "buffer": 15,
  "max_single": 0.10,
  "ind_cap": 0.30,
  "use_dy_filter": true,
  "use_buffer": true,
  "use_ind_cap": true
}
```

## 5. 枚举

- `reject_stage`：`data` 数据不足 / `hard` 硬条件 / `rank` 排名未入 / `live` 落地未买
- `reject_code`：`NO_BAR`、`SUSPENDED`、`NO_FIN`、`EPS_NEG`、`PE_RANGE`、`ROE_LOW`、`YSTZ_LOW`、`DEDS_LOW`、`G_NEG`、`PEG_RANGE`、`PAYOUT_RANGE`、`DY_LOW`、`RANK_OUT`、`LIMIT_UP`、`IND_CAP`、`NO_CASH`
- `not_bought` 同上取子集：`LIMIT_UP`、`IND_CAP`、`NO_CASH`、`SUSPENDED`
- `trade_plan.reason`：`enter` 新进 / `exit` 掉出 / `buffer_out` 跌出缓冲 / `trim` 超配削减 / `rebalance` 无风险再平衡

## 6. 初始灌数（接现有回测结果）

| 现有文件 | 写入 |
|---|---|
| `results/improved_lists.json` | `rebalance_period` + `signal_candidate`（`picks` 为通过硬条件的候选，`chosen` 标记入选；`reject_*` 回填为空） |
| `results/improved_trades.csv` | `trade_plan`（按成交反推，`ref_price=price`）+ `trade_fill`（`mode='paper'`） |
| `results/improved_equity.csv` | `nav_daily`（`units=init_cash`，`nav=nav/init_cash`） |
| `data/pool.json`、`data/fin/*`、`data/div/*`、`data/kline/*` | `security`、`daily_bar`、`fin_report`、`dividend` |
