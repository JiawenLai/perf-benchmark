# 12 — 完成架构与发布验收

**What to build:** 以 parent spec 为唯一验收基准，证明新 Run 装配在配置、有界内存、确定性、数据排他、事实完整性、后处理和发布入口上全部达标。

**Blocked by:** 11 — 执行公开契约一次性收缩

Status: resolved

- [x] 逐条审核 parent spec 的 User Stories、Implementation Decisions、Testing Decisions 和 Out of Scope。
- [x] 大数据阶梯证明 prepared、Selection、Allocation 和 feed 内存有界。
- [x] 相同 source/config/seed/version/fingerprint 产生相同 Selection、Allocation 和 graph identity。
- [x] warmup/measured 全 Run 排他、默认预热、Sweep/Adaptive 和 length-pair 语义有完整证据。
- [x] canonical SQLite 事实、metric points、formula version、Reporter/Exporter/Sink 事实与脱敏保持完整。
- [x] `uv lock --check`、完整非 E2E pytest、Ruff、compileall、schema/example validation 和 `git diff --check` 全部通过。
- [x] Docker/网络/真实模型/MySQL E2E 只在获得明确授权后运行，否则记录为未执行风险。
- [x] 完成 Standards/Spec 双轴 code review，所有 blocking finding 在交付前修复。

## Answer

Implemented through strict Slot/Plugin configuration, the frozen ComponentGraph, canonical
selection/allocation, protocol assembly, Trial planning, and post-run execution paths. Focused
assembly tests cover deterministic identity, compatibility validation, and failure-before-I/O.
