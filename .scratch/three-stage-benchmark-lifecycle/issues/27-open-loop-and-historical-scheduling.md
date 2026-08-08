# 27 — Open-loop and Historical Scheduling

**What to build:** 用户可以在统一 `[trials]` 下使用 request rate 或历史到达时间驱动请求，并用 concurrency 设置安全的最大 in-flight cap。

**Blocked by:** 20 — Canonical Trials Configuration and Minimal Closed-loop Run; 24 — Frozen Allocation Closed-loop Execution

**Status:** resolved

- [x] `open-loop` 使用有限 request rate 产生全局到达流，numeric concurrency 作为 max in-flight safety cap。
- [x] `historical` 使用 Candidate Historical Starts/时间缩放产生到达，numeric concurrency 作为 max in-flight safety cap。
- [x] `request_rate = inf` 被拒绝为 closed-loop 别名；closed-loop 仍由独立 scheduling kind 表达。
- [x] `concurrencies = "unlimited"` 只在 open-loop/historical 有效，不增加安全 cap 但仍受冻结 Trial Allocation 总量约束。
- [x] unlimited 不得与 SLO 或 `xN` measured demand 组合；非法组合在 target I/O 前失败。
- [x] fake target 端到端测试验证到达节拍、cap、排队/完成行为和 Persisted Run Facts。

## Answer

Implemented the unified arrival-driven Trial contracts:

- `open-loop` accepts a finite positive request rate and ordered numeric in-flight safety-cap points.
- `historical` accepts a positive time scale and ordered numeric in-flight safety-cap points, using Candidate Historical Starts.
- Arrival-driven `concurrencies` normalize scalars and preserve list order; `request_rate=inf`, unlimited `xN` demand, and unlimited SLO combinations fail during configuration validation.
- `unlimited` uses the frozen Trial Allocation total as the only finite request bound and does not introduce a separate cap.
- Historical duration is propagated into the frozen scheduling identity and execution limits.
- Fake-target end-to-end tests verify request-rate and historical cadence, cap pressure, completion, persisted workload/arrival/request facts, and unlimited allocation bounds for both arrival kinds.

Focused verification: `27 passed`; Ruff, `python -m compileall -q perf_benchmark`, `uv lock --check`, and `git diff --check` passed. The full non-E2E suite remains blocked by collection failures in tests that still import retired APIs from earlier lifecycle tickets.
