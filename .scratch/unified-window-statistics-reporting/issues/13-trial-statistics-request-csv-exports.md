# 13 — Trial Statistics and Request CSV Exports

**What to build:** 让分析用户得到粒度纯净的统计长表，同时让审计用户可以通过显式选择独立导出 Logical Request/Attempt 明细。

**Blocked by:** 10 — Canonical Metric Criteria Contract

**Status:** resolved

- [x] 默认 Trial CSV 每行表示一个 Trial/window/metric/statistic，不混入请求明细。
- [x] 统计行包含 Trial identity、window bounds/duration、metric、statistic、value、unit、availability 和 unavailable reason。
- [x] 窗口顺序固定，指标和统计行顺序稳定，同一 Result Projection 反复导出可重现。
- [x] `requests-csv` 作为独立导出类型，输出 Logical Request 和 Attempt identities、phase、outcome、timings、token usage 和失败事实。
- [x] 用户必须显式选择 `requests-csv` 才会得到请求明细，不保留过时默认 CSV 布局。
- [x] 大明细导出使用有界 batch 查询，不将全部 Attempt rows 一次加载到内存。

## Answer

默认 CSV 已替换为稳定排序的 Trial/window/metric/statistic 长表，并携带窗口边界、单位、
availability 和 reason。旧的混合请求布局已删除；请求审计只能显式选择 `requests-csv`。

请求导出从 Logical Request 出发左连接 Attempt，因此 rejected/expired 且没有 Attempt 的
请求不会丢失；成功和重试请求保留 logical/attempt identity、outcome、phase、timing、token
usage 和失败字段。读取使用可配置的 `fetchmany` batch，聚焦回归验证最大缓冲行数受限。
