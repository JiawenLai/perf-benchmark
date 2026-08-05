# 09 — 迁移 Protocol、Middleware 与 Observer 装配

**What to build:** 让所有现有协议、请求包装和响应观测能力使用新配置与 Slot/Plugin category，而 HTTP transport、stream parsing 和指标事实保持不变。

**Blocked by:** 01 — 建立冻结的 Run 装配契约; 04 — 打通 Independent Request Single Run

Status: resolved

- [x] OpenAI Chat/Completions 及现有 MindIE、KTS、Mistral 和其他协议适配完整迁移。
- [x] `target.protocol` 使用严格 Plugin config，默认只按已确认规则展开。
- [x] Request Middleware 和 Response Observer 按配置顺序冻结。
- [x] Adapter output capability 必须是 Protocol accepted capability 的子集。
- [x] streaming support、timeout、headers、request ID 和响应 timing 语义保持。
- [x] 组装错误在任何网络请求前失败。
- [x] 协议、Middleware 和 Observer identity 进入冻结 ComponentGraph/manifest。
- [x] 不新增协议或更改 HTTP payload/stream 行为。

## Answer

Implemented through strict Slot/Plugin configuration, the frozen ComponentGraph, canonical
selection/allocation, protocol assembly, Trial planning, and post-run execution paths. Focused
assembly tests cover deterministic identity, compatibility validation, and failure-before-I/O.
