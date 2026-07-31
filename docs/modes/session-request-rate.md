# 会话请求率模式

`session-request-rate` 同时控制请求率、最大活跃会话数和新会话准入策略。

Application 会把配置冻结为 Trial input，并统一调用 `LoadEngine.run_trial(...)`。整个 Trial 只有
一个全局 Turn Permit stream，在 ready Turn 与可接纳的新 Session 之间选择；Session arrival 和
think-time readiness 仍是独立事实，不会伪造 Permit。

```toml
[dataset]
path = "data/conversations.jsonl"
work_dir = "work/session-rate"
[dataset.reader]
kind = "jsonl"
[dataset.adapter]
kind = "openai-conversation"

[workload]
kind = "session-request-rate"
request_rate = 20
arrival = "poisson"
burstiness = 1.0
seed = 2024
max_active_sessions = 100
max_in_flight_requests = 100
think_time = { kind = "fixed", seconds = 1.0 }
session_admission = { kind = "weighted-ready-vs-new", ready_weight = 3, new_session_weight = 1 }
ready_dispatch = "round-robin"
context = { kind = "append-actual-output", max_mb = 64 }
```

准入策略：

- `weighted-ready-vs-new`：在 READY 会话和新会话之间按权重选择；
- `fixed-session-arrival-rate`：以固定 session rate 创建新会话；
- `historical-session-arrival`：按历史会话到达时间创建。

```bash
uv run perf-benchmark validate --config session-rate.toml
uv run perf-benchmark run --config session-rate.toml
```
