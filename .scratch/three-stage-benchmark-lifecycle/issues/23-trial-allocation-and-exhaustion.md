# 23 — Trial Allocation and Pool Exhaustion

**What to build:** 用户可以在执行前冻结多个 Point/repetition 的数据分配，并明确控制 reuse、disjoint、warmup、measured 和 Pool exhaustion 行为。

**Blocked by:** 22 — Unified Selection Policy and Deterministic Candidate Choice

**Status:** resolved

- [x] Point Allocation 默认 `reuse`，Repetition Allocation 默认 `disjoint`，两条轴独立，四种组合的 Allocation Block 语义可验证。
- [x] 一个连续 Pool cursor 先分配 warmup、再分配 measured；Trial Allocation 在执行前冻结。
- [x] measured demand 支持固定正整数或正 `xN` multiplier，不支持 per-Point demand list 或隐式 interpolation。
- [x] `on_exhaustion = fail` 在准备阶段比较完整 Prepared Workload Pool 与 Demand，诊断包含期望、实际和 shortfall。
- [x] `on_exhaustion = cycle` 使用完整 Pool 循环；每次 cycle 创建新的 Logical Request/Session occurrence，只复用 Prepared Workload 内容，不修改 prompt。
- [x] Allocation 测试证明 Trial 不会在运行中动态追加候选。

## Answer

Trial Allocation keeps the existing point/repetition reuse and disjoint block semantics, phase-separated
warmup/measured cursor, fixed or `xN` demand, and preparation-time fail/cycle decisions. Allocation hashes
now read the immutable Parquet Selection artifact through bounded DuckDB batches, so every frozen rank
window remains auditable without reopening the retired SQLite selection table.

Verification: the canonical, Parquet, selection, and allocation focused suites pass (`39 passed`),
with Ruff, compileall, and diff checks passing.
