# 01 — Overall TTFT Statistics Tracer

**What to build:** 让用户首次从完整 Persisted Run Facts 得到可审计的 `overall` TTFT 统计，并能在统一报表中查看该值。这是 schema、Result Projection、metric points、查询、显示和测试的最小端到端 tracer。

**Blocked by:** None — can start immediately

**Status:** resolved

- [x] 当前唯一可写结果 schema 为 v7，非当前 schema 的非空库在修改前失败，不提供 migration 或 adapter。
- [x] formula v6 从 completed Trial 的 Persisted Run Facts 生成 `overall` 窗口边界和 TTFT metric points。
- [x] TTFT 输出 `n`、`eligible_n`、`am`、`std`、`tm`、P1/P5/P10/P50/P90/P95/P99、Min 和 Max。
- [x] 分位数使用 NumPy `inverted_cdf`，标准差使用 `ddof=1`，单样本标准差显示 unavailable。
- [x] 报表查询从当前 formula identity 的 metric points 加载 TTFT，不从内存请求列表重算。
- [x] Console 或 Trial 统一矩阵可显示 `overall` TTFT 的数值、单位、样本数和 unavailable 状态。
- [x] 高层验收测试覆盖 Persisted Run Facts 到可见报表的完整路径。

## Answer

Schema v7 与 formula v6 现已将 completed Trial 的 Persisted Run Facts 投影为
`overall` TTFT 规范统计点，包括 `n`/`eligible_n`、AM、sample std、双侧 10%
trimmed AM、离散分位数与 Min/Max。不可定义的值以 NULL metric point 保存并附带
availability reason；Report Query 只从当前 formula identity 的 metric points 组装统一矩阵。

新增高层 tracer 从事实采集、Trial Projection、SQLite metric points 一直验证到 Trial HTML，
并在投影后改写原始请求时间、插入旧 formula 点，证明可见 `overall` TTFT 仍来自
formula v6 持久化点。聚焦验证：`tests/test_window_statistics.py`、`tests/test_trial_projection.py`、
`tests/test_console_report.py` 及 schema 拒绝测试共 25 项通过；Ruff（相关文件）、results
`compileall` 与 `git diff --check` 通过。
