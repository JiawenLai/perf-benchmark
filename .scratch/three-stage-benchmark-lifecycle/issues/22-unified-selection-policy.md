# 22 — Unified Selection Policy and Deterministic Candidate Choice

**What to build:** 用户可以用一个 Selection Policy 按确定性全局优先级筛选完整 Workload Candidates，并在排序后应用 token 条件和 per-user quota。

**Blocked by:** 21 — DuckDB/PyArrow Prepared Dataset and Workload

**Status:** resolved

- [x] Selection 不再暴露独立 Orderer 或 Selector Plugin seam，且不引入重复 Trial 数量限制。
- [x] 所有 Candidate 都有 `created` 时按 created time；都没有时按多文件读取 list 顺序；created presence 混用在准备阶段失败。
- [x] 全局排序优先于 per-user quota 和最终 Selection Demand 截断。
- [x] input-token bounds、User Key 全有/全无约束和完整 Conversation Candidate 语义可验证。
- [x] source usage 已有 input/output token 时直接复用；缺失时 tokenizer 只计算一次。
- [x] Selection identity、顺序、Demand 和 provenance 可重放；不使用 stable_hash，也不向用户显示 rank。

## Answer

Selection now publishes a single identity-bearing Parquet `SelectionArtifact` for ordered candidate
IDs. Workload materialization and allocation read it through bounded DuckDB batches, so the runtime no
longer depends on a temporary SQLite selection table. Existing deterministic ordering, quota, token,
conversation, demand, seed, and provenance rules remain frozen in the one Selection assembly boundary.

Verification: the canonical, Parquet, selection, and allocation focused suites pass (`39 passed`),
with Ruff, compileall, and diff checks passing.
