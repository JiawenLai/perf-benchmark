# 20 — Canonical Trials Configuration and Minimal Closed-loop Run

**What to build:** 将调度配置统一到 `[trials]`，并让用户可以用最小的单点 closed-loop 配置完成一次端到端 Run。

**Blocked by:** None — can start immediately.

**Status:** resolved

- [x] `[trials]` 支持 `kind = "closed-loop"`、scalar/list `concurrencies` 等价、`repetitions` 默认值、固定或 `xN` measured demand、allocation defaults、global seed 和 `max_duration`。
- [x] 旧 `[workload]`、`[traffic]`、`single`/`sweep`、`mode`、旧 `duration` 和重复数量字段被拒绝并删除，不增加兼容别名。
- [x] 一个最小 closed-loop Point 能通过 Preparation、Load Execution 和 Result Processing 完成，并产生 durable Run/Trial facts。
- [x] 配置错误在 target I/O 前以明确、脱敏的诊断失败。
- [x] 端到端测试通过现有 `run_benchmark` seam 验证外部行为。

## Answer

Implemented the canonical `[trials]` surface for the first closed-loop lifecycle slice. `ClosedLoopTrialsConfig`
accepts scalar or list `concurrencies`, defaults `repetitions` and allocation policy, validates fixed or `xN`
measured candidate demand, parses bounded `max_duration` literals, and persists one top-level `seed`.
Retired `[workload]`, `[traffic]`, `single`/`sweep`, legacy duration, and duplicate repetition fields now fail
strict validation before target I/O. The application projects canonical trials into the existing fixed-concurrency
engine internally, while Preparation, Load Execution, and Result Processing publish durable Run/Trial facts.

Verification: `15 passed` in `tests/test_canonical_trials.py`; Ruff, Python compilation, and diff checks pass.
The full suite was run once and stopped during collection with 10 errors because the remaining legacy tests still
import the deleted `single`/`sweep` planner types and `configured_trial_assembly`; updating those tests belongs to
the later lifecycle tickets.
