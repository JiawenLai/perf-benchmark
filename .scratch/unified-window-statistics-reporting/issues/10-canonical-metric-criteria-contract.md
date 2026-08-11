# 10 — Canonical Metric Criteria Contract

**What to build:** 让 Metric Catalog、SLO、Sweep Guard 和 Capacity Criterion 使用与报表完全相同的 metric/statistic 契约，避免判定层和显示层各自解释指标名。

**Blocked by:** 05 — Windowed Workload Throughput; 06 — Window-Clipped Concurrency Statistics; 07 — Lifecycle, Session, Cache and Goodput Statistics; 08 — TPOT Token-Weighted Mean; 09 — Prefill and Decode Weighted Means

**Status:** resolved

- [x] Metric Catalog 为每个 canonical metric 声明允许的 `n/am/std/tm/hm/twm/percentile/min/max` 子集和单位。
- [x] Metric Criterion 只接受 Catalog 声明的 metric/statistic 组合，未知项在运行前列出合法值并失败。
- [x] `mean`、`median`、`trimmed_mean_10pct` 和旧拼接 metric 名不作为 Trial Statistics alias 接受。
- [x] SLO、Sweep Guard 和 Capacity Criterion 只从当前 Result Projection metric points 取值，不从 Online Observation 或报表对象取值。
- [x] unavailable metric point 按现有 quality 契约显式传播，不被当作零或回退到其他窗口。
- [x] repetition-v2 Point Summary 的 median、mean、MAD、CV、trimmed mean 和 bootstrap CI 保留为跨 Trial 二阶统计，不被误删。

## Answer

The Metric Catalog now covers every metric in the canonical Trial matrix with an explicit unit and
allowed statistic set. Distribution metrics use the formula-v6 names, scalar metrics accept only
`value`, and sample counts use the `samples` unit. Criterion validation rejects legacy aliases such
as `e2el`, `mean`, `median`, `trimmed_mean_10pct`, and joined metric names before a Run starts.

SLO, Sweep Guard, Capacity, and adaptive observations now keep canonical `e2e.p50`-style keys and
read only available formula-v6 metric points. An unavailable current point cannot fall back to an
older formula row. Repetition-v2 Point Summary names remain unchanged because they are explicitly
cross-Trial statistics rather than Trial aliases.

Verification: Catalog, adaptive, repetition, Result Projection, and result-store regressions pass
(`119 passed`); Ruff, `compileall`, and `git diff --check` pass.
