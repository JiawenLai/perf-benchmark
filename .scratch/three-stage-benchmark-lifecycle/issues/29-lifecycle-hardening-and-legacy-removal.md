# 29 — Lifecycle Hardening and Legacy Removal

**What to build:** 用户可以依赖完整三阶段生命周期、结果交付隔离和严格新契约运行，而不会被旧配置、旧 metric 名称或 payload 生命周期泄漏影响。

**Blocked by:** 28 — Adaptive SLO Search and Sweep Termination

**Status:** resolved

- [x] Result Projection、report、export 和 remote sync 各自拥有独立 Post-process Execution；交付失败/重试不改变 completed Run 或 Projection 状态。
- [x] Prepared Dataset、Prepared Workload、Selection、Persisted Run Facts 和 Result Projection 的依赖 identity 可验证；无法证明等价时重建或失败。
- [x] 删除 Prepared artifacts 后仍可从 Persisted Run Facts 重投影、报告和导出，结果事实不依赖 source/payload artifact。
- [x] prompt、response body、media bytes、credentials 和 authorization headers 不进入 Prepared Workload、Execution Plan 或 Persisted Run Facts。
- [x] 取消、中断、fact ingestion failure、drain failure 和 cleanup failure 保留脱敏审计事实，重试创建新 Run identity。
- [x] 旧 `[workload]`/`[traffic]`、旧 planner/field、独立 Orderer/Selector seam、旧 metric 拼接名和兼容 fallback 被直接删除。
- [x] 主 `run_benchmark` acceptance suite 覆盖 ordinary Run、fixed Sweep、Adaptive Sweep、open-loop、historical、cycle/fail、失败恢复和 payload-free retention。

## Answer

Lifecycle hardening is implemented across the three-stage boundary. Prepared artifacts now carry frozen identity references, and Prepared Workload feeds reject unverifiable or tampered dependencies. Result Projection is immutable and independently validated before report, export, or remote delivery; each post-process attempt is persisted in its owning execution store, and delivery failures only update retry/outbox diagnostics. Persisted configs, manifests, facts, request errors, and post-process diagnostics are sanitized so prompts, responses, credentials, authorization headers, and media payloads are excluded.

The retired workload/traffic and legacy planner/test seams were removed, and canonical `trials` configuration is used throughout the lifecycle tests. Run-scoped preparation cleanup, cancellation, ingestion, drain, and post-run synchronization preserve completed state while recording redacted audit diagnostics.

Focused verification: `162 passed` across adaptive/canonical trials, projection artifacts, artifact dependency identity, report export, post-run sync, fact ingestion, dataset cache lifecycle, trial execution, and result-store suites. Ruff, `python -m compileall -q perf_benchmark`, and `git diff --check` also pass.
