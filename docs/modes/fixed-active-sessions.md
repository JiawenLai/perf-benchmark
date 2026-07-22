# 固定活跃会话模式

`fixed-active-sessions` 用于多轮会话，保持指定数量的活跃 Session，并在 turn 之间使用显式 think time。

会话 workload 必须使用 `dataset.builder = "conversation"`。

```toml
[dataset]
path = "data/conversations.jsonl"
format = "jsonl"
adapter = "conversation-recipe"
recipe = "openai-conversation"
builder = "conversation"
work_dir = "work/conversations"

[workload]
kind = "fixed-active-sessions"
active_sessions = 32
max_in_flight_requests = 32
duration_s = 300
think_time = { kind = "fixed", seconds = 2.0 }
context = { kind = "recorded" }
skip_first_turn = false
error_policy = "end-session"
max_turn_retries = 1
```

`think_time.kind` 支持：`zero`、`fixed`、`distribution`、`recorded-completion-gap`、`arrival-gap-approximation`。

```bash
uv run perf-benchmark run --config fixed-sessions.toml
```
