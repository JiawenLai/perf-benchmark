# 11 — 通过 SSE 发布 Run 状态和持久化事件

**What to build:** 让 Web/TUI 客户端通过 SSE 观察 Run 进度、状态、日志和已持久化事实。

**Blocked by:** 10 — 实现 Web 控制面的 Run API

**Status:** resolved

- [x] SSE 事件来自 durable Fact/Run 状态，不来自无法重放的临时内存摘要。
- [x] 事件带 runId/trialId、event ID 和顺序信息。
- [x] 客户端断线重连可以从最后 event ID 继续观察。
- [x] 订阅者不能反向修改 scheduler 或 runtime state。
- [x] 事件发布失败有明确诊断，不静默吞错。

## Resolution evidence

Commit `37d8981` adds the bounded Run event hub and SSE carrier over committed
Run/Facts state, stable event IDs/sequences, Last-Event-ID replay, read-only
subscriptions, and explicit delivery failure diagnostics. Coverage is in
`tests/test_run_events.py` and `tests/test_web_dashboard.py`.
