# 21 — 扩展多模态、音频和视频 Protocol 路径

**What to build:** Canonical Content Parts 经过 Protocol Adapter 和 Go Runtime 执行至少一个多模态场景。

**Blocked by:** 18 — 统一 Protocol capability negotiation; 20 — 实现 Go HTTP streaming Runtime Adapter

**Status:** resolved

- [x] text/image/audio/video 内容不会在 canonical 到 wire 的过程中静默丢失。
- [x] media locator、编码、大小和 capability 诊断可追溯。
- [x] 不支持的模态在准备/发送前明确失败。
- [x] 多模态 Attempt/Session Facts 与文本场景使用同一语义。
- [x] 至少一个真实厂商风格的多模态 fake target 集成测试通过。

Evidence: the Go runtime adapter now accepts canonical JSON multimodal bodies and
explicit multipart payloads (including base64 audio/video/image bytes), preserves
media diagnostics on the started event, decodes OpenAI Responses-style and
transcription JSON responses, and reports malformed SSE/JSON as protocol errors.
`go test -race ./...`, `go vet ./...`, and `go build ./cmd/goadapter` pass. The
fake-target tests cover text/image/audio/video JSON content and an OpenAI-style
audio transcription multipart request.
