# 固定活跃会话模式

`fixed-active-sessions` 用于多轮会话，保持指定数量的活跃 Session，并在 turn 之间使用显式 think time。

Application 会把配置冻结为 Trial input，并统一调用 `LoadEngine.run_trial(...)`。
同一 Session 最多一个 Turn 在途；Attempt completion、think-time timer 和新 Session input 由同一个
loop 按稳定顺序处理。
think-time 到期只让下一 Turn ready，不创建 Permit。

会话 workload 会自动选择 conversation builder；dataset adapter 必须声明支持
conversation unit。

```toml
[dataset]
path = "data/conversations.jsonl"
work_dir = "work/conversations"
[dataset.reader]
kind = "jsonl"
[dataset.adapter]
kind = "openai-conversation"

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
