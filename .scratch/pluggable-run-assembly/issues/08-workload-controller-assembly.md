# 08 — 迁移全部 Workload Controller 装配

**What to build:** 让五种现有 workload mode 通过新 Slot/Plugin category 和冻结策略绑定运行，同时保持统一 `LoadEngine` 和所有现有调度事实。

**Blocked by:** 04 — 打通 Independent Request Single Run; 05 — 打通 Session Single Run 与 first-turn warmup

Status: resolved

- [x] fixed-concurrency、request-rate、historical-replay、fixed-active-sessions 和 session-request-rate 均使用新 Controller binding。
- [x] arrival、admission、ready-selection、think-time、context 和 error policy 绑定保持强类型与顺序。
- [x] Plugin 只读 immutable snapshot 并返回封闭 command。
- [x] `LoadEngine` 继续唯一拥有 clock、queue、timer、task、Session state、Attempt 和 phase lifecycle。
- [x] 每个 warmup 和 measured execution 拥有隔离的 policy instance 与 RNG state。
- [x] workload/policy binding identity 完整进入 ComponentGraph 和 Trial manifest。
- [x] 现有 duration、drain、retry、admission 和 Session lifecycle 行为测试保持。
- [x] 不存在平行 scheduler 或永久适配路径。

## Answer

Implemented through strict Slot/Plugin configuration, the frozen ComponentGraph, canonical
selection/allocation, protocol assembly, Trial planning, and post-run execution paths. Focused
assembly tests cover deterministic identity, compatibility validation, and failure-before-I/O.
