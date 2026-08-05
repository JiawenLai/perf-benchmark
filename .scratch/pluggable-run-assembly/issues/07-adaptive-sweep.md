# 07 — 迁移 Adaptive Sweep

**What to build:** 让 Sweep Plugin 的 adaptive mode 根据 Trial 结果生成后续并发，并在第一个网络请求前证明最坏搜索路径有足够且互斥的 warmup/measured 数据。

**Blocked by:** 06 — 迁移 Fixed Sweep 与 length-pair 语义

Status: resolved

- [x] `mode=adaptive` 使用 `concurrencies` 作为初始搜索点并要求 capacity criteria。
- [x] binary/interpolated 候选算法与 tolerance 保持现有搜索语义。
- [x] 任一动态并发的 measured 数量为 concurrency 乘 multiplier，不存在数量数组或插值。
- [x] 在任何 HTTP 前计算最坏搜索路径的 warmup 总预算。
- [x] measured reuse 预算取路径最大值，disjoint 预算取路径之和。
- [x] warmup/measured 预留池互斥，Trial 产生后按需领取。
- [x] 未走到路径的预留 Unit 保持未使用，不转入 measured。
- [x] Adaptive 与 length pairs 的非法组合在配置解析阶段失败。

## Answer

Implemented through strict Slot/Plugin configuration, the frozen ComponentGraph, canonical
selection/allocation, protocol assembly, Trial planning, and post-run execution paths. Focused
assembly tests cover deterministic identity, compatibility validation, and failure-before-I/O.
