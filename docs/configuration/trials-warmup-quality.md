# Trials、Warmup 与 Quality

`trials` 决定调度模式、实验点、重复次数和正式候选数量；`warmup` 为每个 Trial
规划独立预热数据；`quality` 定义请求 goodput 和 Trial 质量条件。

## Trial Planner

`[trials]` 必须显式配置。独立请求使用 `closed-loop`、`open-loop` 或 `historical`；
Session 使用 `fixed-active-sessions` 或 `session-request-rate`。单点与多点使用同一套结构：

```toml
[trials]
kind = "closed-loop"
concurrencies = [1, 2, 4, 8]
measured_candidates_count = "x10"
repetitions = 3
max_duration = "2m"

[trials.allocation]
points = "reuse"
repetitions = "disjoint"
on_exhaustion = "cycle"
```

`measured_candidates_count` 是每个 Trial 的精确数量，或按该点并发上限计算的 `"xN"`。
`allocation.points` 和 `allocation.repetitions` 分别决定实验点之间、重复之间是复用还是分离
候选窗口。所有窗口都在第一个目标服务 HTTP 请求前冻结。

Session Trial 直接在同一 `[trials]` discriminated union 中配置，不使用额外 workload/traffic 表。
两种模式都要求 `max_in_flight_requests`、`think_time`，并可配置 `context`、
`skip_first_turn`、`max_request_turns`、`error_policy` 与 `max_turn_retries`。
`fixed-active-sessions` 使用 `active_sessions`；`session-request-rate` 使用
`request_rate`、`max_active_sessions`、`session_admission` 和 `ready_selection`。
源数据 Session Membership 必须由 Dataset Profile 显式提供 `session_key` 和 `turn_ordinal`。

## SLO 容量搜索

配置 `trials.slo` 后，`concurrencies` 是搜索种子点；Planner 在已预留的最坏路径内搜索，
不会在运行中重新 Selection。

```toml
[trials]
kind = "closed-loop"
concurrencies = [1, 8, 32, 64]
measured_candidates_count = "x10"

[trials.slo]
method = "interpolated"
concurrency_tolerance = 1

[[trials.slo.criteria]]
metric = "ttft"
statistic = "p95"
operator = "<="
threshold = "1000ms"
```

`method` 可选 `interpolated` 或 `binary`。开环和历史模式配置
`concurrencies = "unlimited"` 时不能使用 SLO 搜索。

## Warmup Planner

当前独立请求 Trial 支持三种预热策略：

| `kind` | 字段 | 用途 |
|---|---|---|
| `disabled` | 无 | 关闭预热 |
| `request-count` | `count`、`concurrency` | 按固定数量预热 |
| `request-ratio` | `ratio`、`concurrency` | 按正式数量比例预热 |

```toml
[warmup]
kind = "request-count"
count = 100
concurrency = 8
```

未配置 `warmup` 时默认使用 1 条、1 并发的 request-count 预热。预热候选与所有
measured 窗口互不重叠，且不进入 measured 指标或质量判定。

Session Trial 未配置 `warmup` 时默认使用 `first-turn`；也可显式关闭。`first-turn`
只适用于 Session，request-count/request-ratio 只适用于独立请求。

可运行的五种 Trial 配置见 [canonical 配置示例](canonical-examples.md)。

## Quality

`quality.goodput` 对单个成功请求判定；`quality.sweep_guard` 和 `quality.capacity` 对 Trial
聚合指标判定。

```toml
[[quality.goodput]]
metric = "ttft_ms"
operator = "<="
threshold = 1000

[[quality.capacity]]
metric = "ttft"
statistic = "p95"
operator = "<="
threshold = "1000ms"

[quality.client_health]
max_event_loop_lag_ms = 100
max_result_queue_utilization = 0.90
```

Goodput 指标支持 `ttft_ms`、`e2e_ms`、`tpot_ms` 和 `decode_throughput`。
省略 Quality 时不设质量门槛。
