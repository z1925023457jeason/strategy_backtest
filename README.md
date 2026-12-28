# 红利质量 · 低估值成长（改进版 v3）策略回测与实盘工作台

A 股季度调仓的红利质量策略：财务/分红/行情数据管线 → 选股与回测 → 下一期调仓计划 → 本地 Web 工作台（配置试算、模拟盘 / 实盘账本、每日增量更新）。

## 目录

```
strategy_backtest/
├─ 01_universe.py ~ 12_regression.py   # 数据抓取、红利池、回测引擎、归因与回归
├─ 13_proto_data.py                    # 生成 results/prototype_data.json（工作台数据源）
├─ 16_mktcap.py                        # 流通市值 data/mktcap.json（规则/选股 min_mcap）
├─ run_quarter.py                      # 下一期调仓计划（结果写 results/next_quarter.json）
├─ run_daily.py                        # 每交易日增量更新行情/市值 + 刷新实盘账本
├─ trade_cal.py                        # 交易日历（data/trade_cal.json，上交所休市安排）
├─ data/                               # 行情、财务、分红、指数、交易日历、流通市值
├─ results/                            # 回测结果、原型数据、下期计划、报告
├─ workbench/                          # 本地 Web 工作台（Python 标准库 + SQLite + 原生前端）
└─ docs/                               # 字段设计等文档
```

## 快速开始

```bash
# 1) 每交易日收盘后增量更新（非交易日自动跳过）
python run_daily.py
python run_daily.py --install-task      # 注册计划任务 StrategyDailyUpdate（周一至周五 15:35）

# 2) 启动工作台 http://127.0.0.1:8765/
cd workbench && python server.py --open

# 3) 生成/刷新下期调仓计划（工作台「下期计划」页也可一键运行）
python run_quarter.py --offline --source ledger --ledger results/ledger_snapshot.json
```

- 交易日历：`python trade_cal.py` / `python trade_cal.py --check`
- 流通市值：`python 16_mktcap.py`（全池抓取）；`python 16_mktcap.py --enrich-only`（回填原型候选）
- 工作台细节、API、账本口径与常见问题见 [workbench/README.md](workbench/README.md)；账本表结构见 [docs/field_design.md](docs/field_design.md)。

## 约定

- 回测与模拟盘口径：初始 100 万、10 只、买 0.10% / 卖 0.15%，调仓日为季度首月首个交易日开盘，单只上限 10%、行业上限 30%。单只上限可在工作台「配置」页修改（写入 SQLite，并随账本快照 / `--max-single` 传给 `run_quarter.py`），仅作用于下期计划的单只目标金额与资金校验；历史回测 / 模拟盘变体仍为按 10% 预生成的记录。
- 实盘账本：`account.start_date` 可指向回测期次、行情已覆盖的延伸交易日，或更晚的交易日（空仓待启动）；延伸期按 `data/index.json` 交易日逐日收盘估值，支持手工补录成交、部分成交、未成交与出入金/分红/费用。
- 下期计划：输出带 `asof / preview` 与 `fund` 资金校验；工作台对「预演版 / 计划落后于行情或账本 / 资金不足 1 手 / 现金占比过高」给出提示。正式版需在调仓日前一交易日收盘后、行情源补齐后重跑（勾选「联网更新数据」）。
- `data/` 与 `results/` 纳入版本管理；`workbench/data/`（本地 SQLite）、`results/ledger_snapshot.json`、`results/daily.log` 等运行时产物不入库。
