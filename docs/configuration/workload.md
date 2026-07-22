# Workload 配置

共有五种 workload：

| `kind` | 必要字段 |
|---|---|
| `fixed-concurrency` | `concurrency` |
| `request-rate` | `request_rate`、`max_in_flight_requests` |
| `historical-replay` | `max_in_flight_requests` |
| `fixed-active-sessions` | `active_sessions`、`max_in_flight_requests`、`think_time` |
| `session-request-rate` | `request_rate`、`max_active_sessions`、`max_in_flight_requests`、`think_time`、`session_admission` |

所有 workload 都支持 `drain_timeout_s`，默认 60 秒。各模式的完整语义见 [Modes](../modes/fixed-concurrency.md)。
