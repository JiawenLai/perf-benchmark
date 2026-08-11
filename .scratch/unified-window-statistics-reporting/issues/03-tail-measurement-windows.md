# 03 — Tail Measurement Windows

**What to build:** 让用户在完整 Trial 统计之外，可独立查看尾部 30 秒和去掉 measured 开头 20% 后的请求分布。

**Blocked by:** 02 — Overall Request and Session Distributions

**Status:** resolved

- [x] `last30s` 边界是 measured 结束前最多 30 秒，Trial 不足 30 秒时使用完整 measured 时长。
- [x] `drop_first_20pct` 按 measured 墙钟时间去掉开头 20%，不按样本数裁剪。
- [x] 请求级分布只纳入 started 和 completed 都落在窗口内的成功请求。
- [x] 两个窗口的开始、结束、时长和 availability 作为 versioned Trial window 事实持久化。
- [x] 无合格样本时统计点保留为 NULL/unavailable，不回退或复制 `overall`。
- [x] 统一报表可将 `overall`、`last30s` 和 `drop_first_20pct` 横向比较。

## Answer

Formula v6 现以 measured 墙钟边界确定两个 tail 窗口：`last30s` 从
`max(measured_start, measured_end - 30s)` 开始，`drop_first_20pct` 从
`measured_start + 20% * measured_duration` 开始，两者都以 measured end 结束。
请求分布在 SQLite Persisted Run Facts 上同时约束 `started_ns >= start`
和 `completed_ns <= end`，不对跨边界请求做部分计入。

新增公式回归锁定了不足 30 秒 Trial 的完整 `last30s` 边界与基于时间的
20% 起点。高层投影回归用恰好落在边界、跨越开始边界和超过 measured end
的请求验证完整落窗过滤，并核对 `trial_windows` 的精确纳秒开始/结束/时长、
availability 和 formula v6 identity。无样本分布保留 NULL + `unavailable`
metric point，Trial HTML 在同一矩阵中显示 Overall、Last 30s 与 Drop first 20%。

投影/存储/Console/报表导出/公式聚焦回归 `74 passed`；相关 Ruff、results
`compileall` 与 `git diff --check` 通过。
