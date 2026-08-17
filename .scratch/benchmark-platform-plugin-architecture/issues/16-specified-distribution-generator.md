# 16 — 实现指定分布的 Dataset Generator

**What to build:** 用户可以按明确长度、轮次、模态和 arrival 相关分布生成冻结 Canonical Dataset。

**Blocked by:** 15 — 实现 Dataset Analyzer 统计产物

**Status:** resolved

- [x] Generator 接收严格 typed distribution 配置。
- [x] 所有随机性从 Global Seed 派生稳定标记子流。
- [x] 生成结果经过 Canonical Dataset/Workload View 校验。
- [x] 生成产物在 Load Execution 前冻结并带 provenance。
- [x] 非法分布、空产物和不可满足约束在准备阶段失败。

## Resolution evidence

Commits `248c65a` and `199f106` persist the global seed, normalized typed
generation configuration, stable generated artifact identity, and preparation
journal provenance, while rejecting empty output before Canonical publication.
Distribution, mode, deterministic concurrency, and global-seed coverage passes
in `tests/test_generation_distributions.py`, `tests/test_generation_modes.py`,
`tests/test_deterministic_generation_concurrency.py`, and
`tests/test_global_seed_generation.py`.
