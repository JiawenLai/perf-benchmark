# 01 — 退役 Run Plan 与 profile-driven generation

**What to build:** 删除当前没有产品需求的批量 Run Plan 和 profile-driven generation，让用户只看到受支持的命令，并让 Explicit Synthetic Distribution 插件只消费显式配置的分布。

**Blocked by:** None — can start immediately

**Status:** resolved

- [x] 顶层 CLI 不再暴露 `run-plan` 或 `profile-generation`，旧名称不保留 alias。
- [x] generation profile 的生成、读取、校验、fingerprint 和 conversation shape 还原行为被删除。
- [x] synthetic source 中出现 profile 引用时明确失败，不再把 profile 文件计入 source dependencies。
- [x] constant、uniform、normal、Poisson、Zipf 和 custom weighted distribution 仍可确定性生成数据。
- [x] 显式配置的多轮 synthetic distribution 仍可工作，但不再从 profile 推导 shape。
- [x] 相关测试和当前状态文档不再声明已删除的命令或 profile-driven 行为。

## Answer

已删除退役命令和 generation profile 实现，并固化显式 synthetic distribution 边界。
