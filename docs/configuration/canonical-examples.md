# Canonical 配置示例

以下片段只展示需要替换的 Dataset/Trial/Results 区域；目标服务统一使用：

```toml
[target]
base_url = "http://127.0.0.1:8000"
model = "your-model"

[target.protocol]
kind = "openai-chat"
```

## Closed loop

```toml
[dataset]
path = "requests.jsonl"
profile = "openai-messages"
work_dir = "work/closed-loop"

[trials]
kind = "closed-loop"
concurrencies = [4]
measured_candidates_count = 100

[results]
database = "results/closed-loop.db"
```

## Open loop

```toml
[dataset]
path = "requests.jsonl"
profile = "openai-messages"
work_dir = "work/open-loop"

[trials]
kind = "open-loop"
request_rate = 20
arrival = "poisson"
burstiness = 1.0
concurrencies = [32]
measured_candidates_count = 100

[results]
database = "results/open-loop.db"
```

## Fixed active Sessions

```toml
[dataset]
path = "conversations.jsonl"
profile = "sharegpt-multi"
work_dir = "work/fixed-sessions"

[dataset.conversation_partition]
kind = "conversation-key"

[trials]
kind = "fixed-active-sessions"
active_sessions = 8
max_in_flight_requests = 16
measured_candidates_count = 100

[trials.think_time]
kind = "zero"

[warmup]
kind = "first-turn"
count = 8

[results]
database = "results/fixed-sessions.db"
```

## Session request rate

```toml
[dataset]
path = "conversations.jsonl"
profile = "sharegpt-multi"
work_dir = "work/session-rate"

[dataset.conversation_partition]
kind = "conversation-key"

[trials]
kind = "session-request-rate"
request_rate = 40
arrival = "poisson"
max_active_sessions = 64
max_in_flight_requests = 64
measured_candidates_count = 200
ready_dispatch = "round-robin"

[trials.think_time]
kind = "fixed"
seconds = 0.25

[trials.session_admission]
kind = "weighted-ready-vs-new"
ready_weight = 1
new_session_weight = 1

[results]
database = "results/session-rate.db"
```

## Reporter、Exporter 与 Sink

```toml
[results]
database = "results/run.db"

[[results.reporters]]
kind = "console"

[[results.exporters]]
kind = "html"
output = "results/run.html"

[[results.sinks]]
kind = "mysql"
connect_timeout_s = 5
```

MySQL 凭据只从 `PERF_MYSQL_*` 环境变量读取。
