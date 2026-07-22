# 固定请求率模式

`request-rate` 是开环模式，按目标 RPS 生成请求到达时间。

```toml
[workload]
kind = "request-rate"
request_rate = 20
arrival = "poisson"       # deterministic | poisson | gamma
burstiness = 1.0
seed = 2024
max_in_flight_requests = 100
duration_s = 300
drain_timeout_s = 60
```

- `deterministic`：固定间隔；
- `poisson`：泊松到达；
- `gamma`：可通过 `burstiness` 控制离散程度；
- `max_in_flight_requests` 防止在途请求无限增长；
- `duration_s` 省略时在数据耗尽后停止。

```bash
uv run perf-benchmark run --config request-rate.toml
```
