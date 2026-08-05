# 03 — 迁移 Selector、Orderer 与 Selection Allocator

**What to build:** 让使用者能以有序 Selector Plugin 链选择数据、以唯一 Orderer Plugin 定义供给顺序，再由固定 Allocator 为 Trial 生成可追溯且数量可证明的分配。

**Blocked by:** 01 — 建立冻结的 Run 装配契约; 02 — 迁移数据准备 Plugin 装配

Status: resolved

- [x] Selector 支持 0..N 个有序 Plugin，每个 Plugin 在 SQLite relation 上过滤、limit、quota 或 rank。
- [x] 每个 Selector 记录 Plugin identity、`before_count` 和 `after_count`。
- [x] 中间不足产生警告但完成整链，最终不足在网络前失败并报告完整缺口。
- [x] Orderer 只改变顺序不改变集合，Composite keys 按声明顺序生效，最后使用 `unit_id` 破除平局。
- [x] `measured_count`、`measured_count_multiplier` 和默认 `all` 语义严格互斥。
- [x] `measured_allocation` 支持 reuse/disjoint 且默认 disjoint，多 Trial `all + disjoint` 被拒绝。
- [x] Allocator 而非 Trial Planner 拥有 rank ranges、数量预算、warmup/measured 排他和 allocation identity。
- [x] 探索性 Selection 代码被审核后保留、改写或删除，不保留平行模型。
- [x] 大数据阶梯证明 Selection/Allocation Python 内存不随候选总数增长。

## Answer

Implemented through strict Slot/Plugin configuration, the frozen ComponentGraph, canonical
selection/allocation, protocol assembly, Trial planning, and post-run execution paths. Focused
assembly tests cover deterministic identity, compatibility validation, and failure-before-I/O.
