# 19 — 验证一个扩展文本流式 Protocol Adapter

**What to build:** 一个非核心硬编码的 Protocol Adapter 完成 canonical request 编码、流式响应解析和标准错误映射。

**Blocked by:** 18 — 统一 Protocol capability negotiation

**Status:** resolved

- [x] Adapter 可由 Profile/Run Snapshot 显式绑定。
- [x] Adapter 产生标准 request/stream/completion/error 事件。
- [x] record-specific 不可编码内容在发送前产生 terminal protocol error。
- [x] Protocol 不重新解释 Dataset source schema 或调度语义。
- [x] fake target contract test 证明兼容失败不会发出 HTTP 请求。

Evidence: the registered `openai-chat` Protocol Adapter uses the canonical
encoder/decoder boundary, emits normalized response events, and maps decode
failures to `ProtocolDecodeError`. `tests/test_canonical_protocol_boundary.py`,
`tests/test_openai_chat_protocol.py`, and `tests/test_responses_protocol.py`
cover pre-I/O incompatibility and stream terminal/error behavior.
