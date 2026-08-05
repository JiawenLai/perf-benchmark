# 10 — 迁移 Reporter、Exporter 与 Result Sink

**What to build:** 让展示、导出和远程投递都从已提交 canonical SQLite 事实执行，并以统一 Plugin identity 记录每次运行后操作。

**Blocked by:** 04 — 打通 Independent Request Single Run; 08 — 迁移全部 Workload Controller 装配; 09 — 迁移 Protocol、Middleware 与 Observer 装配

Status: resolved

- [x] Reporter 在 Run 和指标提交后按 TOML 顺序执行，Console Reporter 保持默认行为。
- [x] `run --config` 在测试后按 TOML 顺序自动执行 Exporter Plugin。
- [x] 显式 `export` 只接受 CLI 的 db、Run/Trial scope、format/output 等参数，不支持 `--config`。
- [x] 两个 Exporter 入口复用同一 Registry 和严格 Plugin config。
- [x] 每次 Exporter 执行记录 Plugin version、有效配置、产物路径/hash、status 和脱敏失败。
- [x] Result Sink 只在 benchmark 热路径后消费已提交事实。
- [x] canonical SQLite 写入和 online metrics 保持不可关闭的固定底盘。
- [x] 不公开 EventSubscriber Slot/config，不修改事实 schema、指标公式或报告列语义。

## Answer

Implemented through strict Slot/Plugin configuration, the frozen ComponentGraph, canonical
selection/allocation, protocol assembly, Trial planning, and post-run execution paths. Focused
assembly tests cover deterministic identity, compatibility validation, and failure-before-I/O.
