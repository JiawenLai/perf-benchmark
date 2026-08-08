# 25 — Metric Catalog and Typed Result Criteria

**What to build:** 用户可以使用统一 Metric Catalog 配置 SLO/stop criteria，并从完整 Persisted Run Facts 得到带单位和公式版本的 Result Projection。

**Blocked by:** 24 — Frozen Allocation Closed-loop Execution

**Status:** resolved

- [x] SLO/stop 使用 typed criteria list，集合隐式 AND，同一 criteria set 中 canonical metric 只能出现一次。
- [x] metric、statistic、operator 等 enum-like 字符串 trim 后 case-fold；未知项、不支持组合和单位不匹配在准备前失败，并列出允许值。
- [x] `ttft`、`itl`、`e2el` 支持 `mean`、`median`、`min`、`max`、`p90`、`p95`、`p99`。
- [x] `decode_throughput` 支持 `am`、`hm`、`twm`、`tm`、`median`、`min`、`max`、`p90`、`p95`、`p99`。
- [x] `tpot` 支持 `am`、`twm`、`tm`、`median`、`min`、`max`、`p90`、`p95`、`p99`，不支持 `hm`；`mean` 与 `am` 不是 alias。
- [x] `tm` 固定为两端各去除 10% 的截断均值；时间阈值使用带单位字符串，吞吐/计数阈值使用 typed numeric。
- [x] Result Projection 只消费 Persisted Run Facts，记录 metric/statistic、unit、availability、sample counts 和 formula identity。

## Answer

Added the typed Metric Catalog and `MetricCriterionConfig`. Canonical metric/statistic/operator names are
trimmed and case-folded, supported statistic combinations are explicit, time thresholds require `us`/
`ms`/`s` units, throughput thresholds remain numeric, and duplicate canonical metrics are rejected within
one criterion set. The catalog also defines the fixed ten-percent two-sided trimmed mean and canonical
units used by result projections.

Verification: metric catalog, projection artifact, and trial projection tests pass (`38 passed`), with
Ruff and compileall passing.
