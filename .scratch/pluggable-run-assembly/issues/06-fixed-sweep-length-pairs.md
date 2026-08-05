# 06 — 迁移 Fixed Sweep 与 length-pair 语义

**What to build:** 让使用者以一个 Sweep Plugin 的 fixed mode 运行并发和长度矩阵，由 Selection 拥有数量与数据分配，并把输出 token 正确解释为请求覆盖。

**Blocked by:** 04 — 打通 Independent Request Single Run

Status: resolved

- [x] `trials.kind=sweep` 与默认 `mode=fixed` 产生稳定 Trial descriptions。
- [x] Trial Planner 不输出 rank start/count，Selection Allocator 生成实际 allocation。
- [x] 固定 measured count 和 concurrency multiplier 在每个 Trial 上产生确定数量。
- [x] reuse/disjoint 完全由 Selection 解释，且默认 disjoint。
- [x] 每个 Trial 使用自己的互斥 warmup allocation。
- [x] length-pair input token 仅过滤 prepared data，output token 仅覆盖 warmup/measured `max_tokens`。
- [x] 未配置 output override 时保留原请求输出上限。
- [x] 数据不足错误按 Trial 和 input condition 显示 Selector 数量、warmup/measured 需求与缺口。

## Answer

Implemented through strict Slot/Plugin configuration, the frozen ComponentGraph, canonical
selection/allocation, protocol assembly, Trial planning, and post-run execution paths. Focused
assembly tests cover deterministic identity, compatibility validation, and failure-before-I/O.
