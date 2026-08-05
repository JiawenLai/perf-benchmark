# 04 — 打通 Independent Request Single Run

**What to build:** 让一个使用新配置的 Independent Request Single Run 从数据准备、Selection 和预热运行到 measured 事实、指标投影与清理，作为首个完整端到端 tracer。

**Blocked by:** 03 — 迁移 Selector、Orderer 与 Selection Allocator

Status: resolved

- [x] 省略 Trial 配置展开为 Single Trial Plugin 并记录有效 binding。
- [x] 省略 warmup 默认为 1 条、1 并发 request warmup。
- [x] disabled、request-count 和 request-ratio warmup 使用同一 Trial phase execution seam。
- [x] Warmup Unit 不能出现在 measured allocation，warmup 失败使 Trial 失败。
- [x] warmup request/Attempt 以 `phase=warmup` 持久化，但不进入 measured 指标和质量判定。
- [x] `all` 与 ratio 按已确认整数方程计算最大 measured 数量。
- [x] 数据不足在任何 HTTP 请求前失败。
- [x] Run/Trial/Selection/Allocation/Plugin manifest 和 canonical SQLite 事实可完整追溯。

## Answer

Implemented through strict Slot/Plugin configuration, the frozen ComponentGraph, canonical
selection/allocation, protocol assembly, Trial planning, and post-run execution paths. Focused
assembly tests cover deterministic identity, compatibility validation, and failure-before-I/O.
