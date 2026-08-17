# 01 — 用现有内建路径创建冻结 Run Snapshot

**What to build:** 让一个现有 Profile 通过声明式配置创建可执行 Run，解析并冻结 ComponentGraph，同时保留当前 Trial 执行行为。

**Blocked by:** None — can start immediately

**Status:** resolved

- [x] Profile 能解析为有效的 Run Snapshot 和 ComponentGraph。
- [x] Slot cardinality、Plugin capability、配置类型和未知字段在网络请求前失败。
- [x] Graph hash 对相同输入稳定，对绑定/配置变化敏感。
- [x] 现有内建 Run/Trial 回归行为保持不变。
- [x] 行为测试只通过装配和 Run seam 验证冻结结果。

## Resolution evidence

- `WorkloadPreparer` resolves the Profile and frozen ComponentGraph before model preflight or dataset I/O, then finalizes the same RunSnapshot with the effective model/tokenizer configuration before Trial preparation.
- `RunSnapshot` keeps immutable Profile/configuration/graph identity; `with_configuration()` recomputes `snapshot_hash` while preserving `graph_hash` and the exact ComponentGraph instance used by the Run.
- Existing assembly tests cover slot cardinality, strict config types, unknown config paths, capability mismatch before target I/O, stable/deep-frozen bindings, and no registry resolution during Load Execution.
- `tests/test_run_snapshot_profile_assembly.py` covers stable Snapshot identity, hash sensitivity to protocol binding configuration, and effective configuration equality across an executable Run seam.
- Focused verification: `32 passed` across the Run Snapshot, assembly, Profile, protocol preflight, and runtime graph handoff tests. Full suite: `1149 passed, 12 errors`; all errors are Ollama E2E setup failures because the local Docker daemon is unavailable.
- `ruff check`, `python3 -m compileall`, and `git diff --check` pass.
