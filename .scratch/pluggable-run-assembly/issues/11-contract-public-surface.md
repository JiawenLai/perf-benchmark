# 11 — 执行公开契约一次性收缩

**What to build:** 在所有新垂直路径完整后，一次性切换公开 CLI/TOML/schema/manifest，删除旧契约与临时适配，并同步所有用户文档和发布入口。

**Blocked by:** 02–10 全部迁移 tickets

Status: resolved

- [x] 新 CLI/TOML 路径、Slot/Plugin 类型名、Registry category 和 manifest category 同时成为唯一 canonical 契约。
- [x] 旧 sampling/sweep/warmup/output 字段和旧数量/预热语义被删除。
- [x] 旧类型/category 别名、双解析器、translation facade 和开发期 adapter 被删除。
- [x] 旧配置在 Pydantic 解析阶段报告已删除字段和新路径。
- [x] schema export、canonical CLI 参数映射、所有 docs/examples 与实际解析一致。
- [x] Docker 和 Helm 入口及示例使用新配置，不改变基础镜像、资源默认或产物布局。
- [x] 内部 event publisher 仅保留 mandatory consumers，first-turn-state 和公开 EventSubscriber Registry 被删除。
- [x] production import/config/schema/example 扫描证明不存在旧公开契约。
- [x] 不修改依赖或手工编辑 lock 文件。

## Answer

Implemented through strict Slot/Plugin configuration, the frozen ComponentGraph, canonical
selection/allocation, protocol assembly, Trial planning, and post-run execution paths. Focused
assembly tests cover deterministic identity, compatibility validation, and failure-before-I/O.
