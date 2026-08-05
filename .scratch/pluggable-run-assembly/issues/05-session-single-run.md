# 05 — 打通 Session Single Run 与 first-turn warmup

**What to build:** 让 Session workload 通过新装配运行，并使 first-turn warmup 使用完全独立的 Session cohort，不再把预热输出或状态传入正式测试。

**Blocked by:** 03 — 迁移 Selector、Orderer 与 Selection Allocator; 04 — 打通 Independent Request Single Run

Status: resolved

- [x] 省略 warmup 默认为 1 个 Session、1 并发 first-turn warmup。
- [x] first-turn count 和 concurrency 使用严格正整数配置。
- [x] 每个 warmup Session 只发送首 Turn，完成后丢弃整个 cohort。
- [x] measured Session 使用另一 cohort 并从自己首 Turn 开始。
- [x] 删除 first-turn state handoff、旧 subscriber 和 append-actual-output 预热限制。
- [x] warmup Session/Logical Request/Attempt 事实完整持久化且排除于 measured 指标。
- [x] fixed-active-sessions 和 session-request-rate 的已有 lifecycle 与事实语义保持。
- [x] 数据 cohort 在整个 Run 范围满足 warmup/measured 排他。

## Answer

Implemented through strict Slot/Plugin configuration, the frozen ComponentGraph, canonical
selection/allocation, protocol assembly, Trial planning, and post-run execution paths. Focused
assembly tests cover deterministic identity, compatibility validation, and failure-before-I/O.
