# Agent Engineering Documents

这里保存 Agent 在设计、调研和维护代码库时使用的材料，不是用户文档，也不是公开功能承诺。

## 目录

- `concepts/`：架构状态、领域概念和设计解释的工作快照。厨房口语对照见 `concepts/lifecycle-kitchen-map.md`。
- `research/`：外部项目、框架和产品方向调研。
- 生成图（HTML / dataflow JSON）放在仓库根目录 `archify/`，不纳入版本库。

稳定的领域语言和架构决策仍放在 `.agents/domain/CONTEXT.md` 与 `.agents/domain/adr/`。面向使用者的当前实现说明放在 `docs/`。

Agent 使用顺序：先读 `CONTEXT-MAP.md` 和 `.agents/domain/`，只有任务确实涉及对应主题时才读取这里的材料。不要把调研结论当成已实现能力。
