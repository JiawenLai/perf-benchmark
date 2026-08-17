# 20 — 实现 Go HTTP streaming Runtime Adapter

**What to build:** Go worker 执行一个文本 HTTP streaming Trial，并通过固定 Coordinator 产出标准 Facts。

**Blocked by:** 07 — 定义跨进程 command/event 协议; 08 — 实现独立 Run worker 生命周期; 19 — 验证一个扩展文本流式 Protocol Adapter

**Status:** resolved

Implementation note: `runtime/goadapter` now contains the standard-library JSONL
worker, pooled HTTP transport, SSE delta parser, cancellation map, normalized
events, timing/usage payloads, build provenance, and Go tests. Completion was
verified with Go 1.26.6 on darwin/arm64 using `gofmt`, `go test -race ./...`,
`go vet ./...`, `go build ./cmd/goadapter`, and a JSONL start/stop smoke test.

- [x] Go Adapter 支持连接池、并发、流式事件和取消。
- [x] Go Adapter 不改变 Permit、Session、Attempt、Trial boundary 和 terminal state 语义。
- [x] 真实或 fake HTTP target 可完成一个 measured Trial。
- [x] TTFT、completion、error 和 transport timing 进入标准 Facts。
- [x] Go 版本、构建摘要和运行能力进入 Run provenance。
