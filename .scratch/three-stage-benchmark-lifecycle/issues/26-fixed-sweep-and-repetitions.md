# 26 — Fixed Sweep and Repetition Qualification

**What to build:** 用户可以声明一个或多个 concurrency Points 及 repetitions，并按稳定 Point-major 顺序完成完整 Sweep 和资格聚合。

**Blocked by:** 23 — Trial Allocation and Pool Exhaustion; 25 — Metric Catalog and Typed Result Criteria

**Status:** resolved

- [x] scalar `concurrencies = 8` 与 `[8]` 语义一致，多值 list 保留声明顺序。
- [x] 每个 Point 执行完整 `repetitions`，顺序为 Point-major 后 repetition index；不使用 `min_valid_repetitions`。
- [x] 重复 Trial 的 Point/Repeat Allocation 遵守 04 的 reuse/disjoint 语义，并共享同一个 Prepared Workload 只读内容。
- [x] 只有全部要求的 repetitions 有效时 Point 才合格；无效 repetition 保留事实并使 Point unqualified。
- [x] Sweep Point Evidence 聚合 SLO/stop 所需统计和 availability，并可从主 `run_benchmark` seam 验证。

## Resolution

Canonical closed-loop planning preserves declared Point order and emits every repetition before moving to
the next Point. Repetition aggregation now uses `repetitions` as the sole planning and qualification count:
every expected repetition must qualify, missing or invalid repetitions are counted as failures, and each
metric is unavailable until it has all expected samples. The run projection recomputes deterministic robust
Sweep Point evidence from persisted Trial facts, while the application acceptance test verifies the complete
Point-major execution and projected availability through `run_benchmark`.
