# 28 — Adaptive SLO Search and Sweep Termination

**What to build:** 用户可以在 declared concurrency seeds 上运行 tolerance-aware SLO 搜索，并获得确定的 bracket、stop 和 no-bracket 行为。

**Blocked by:** 25 — Metric Catalog and Typed Result Criteria; 26 — Fixed Sweep and Repetition Qualification; 27 — Open-loop and Historical Scheduling

**Status:** resolved

- [x] `[trials.slo]` 存在时 declared numeric concurrencies 按配置顺序作为 seed prefix；`method` 默认 `interpolated`，支持 `binary`，不支持 `search_method`。
- [x] binary 使用 midpoint；interpolated 使用已完成 Result Projection 估计下一点，估计不可用时回退 midpoint。
- [x] 搜索使用 `concurrency_tolerance` 停止，Demand Envelope 不固定假设 tolerance=1，并按实际 Allocation/搜索方法计算 Pool 需求。
- [x] 第一个 pass/fail bracket 形成后停止后续 seed，完成 bracket 内搜索；stop criterion 不能打断已形成的 bracket。
- [x] 所有 seed 都没有 bracket 时正常结束并输出 no-bracket 指导性诊断，不提前配置失败。
- [x] SLO、stop 和 hard failure 的优先级可通过完整 fixed/open-loop/historical 场景验证。

## Answer

Implemented on the canonical `run_benchmark(EffectiveConfig)` seam. Declared SLO seeds run in order with
interpolated or binary refinement, tolerance-aware termination, bracket precedence, stop-before-bracket behavior,
and a normal no-bracket diagnostic. Adaptive demand envelopes reserve the selected search path using the actual
point/repetition allocation policies and reuse/disjoint warmup blocks without expanding a large integer domain.

Result Projection persists typed `slo_*`, `stop_*`, `trial_qualified`, and hard-failure facts. Adaptive observation
reads those facts authoritatively, while fixed sweep stop waits for every repetition in a Point to complete. The
fixed/open-loop/historical tracer verifies seed execution, connector sizing, trial persistence, and scheduling
provenance.

Focused adaptive, projection, canonical trial, repetition, and trial projection tests pass. Full non-E2E collection
still includes pre-existing Ticket 29 migration failures for retired dataset/EffectiveConfig seams; those are not
reintroduced as compatibility APIs here.

Validation completed for this ticket:

- `uv run pytest -q tests/test_adaptive_slo.py tests/test_auto_tuner.py tests/test_canonical_trials.py tests/test_result_projection_artifacts.py tests/test_metric_catalog.py` — 84 passed
- `uv run ruff check perf_benchmark tests` — passed
- `uv run python -m compileall -q perf_benchmark` — passed
- `uv lock --check` and `git diff --check` — passed
