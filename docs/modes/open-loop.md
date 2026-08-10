# 开环模式

`open-loop` 按目标 RPS 生成请求到达时间。Application 会把每个并发上限冻结为 Trial
input，并统一调用 `LoadEngine.run_trial(...)`。整个 Trial 只有一个全局 Permit stream；到期
Permit 因容量或候选不足无法使用时，立即记录为 Unmet Permit，不保留 debt。

```toml
[trials]
kind = "open-loop"
concurrencies = [50, 100]
request_rate = 20
arrival = "poisson"
burstiness = 1.0
measured_candidates_count = 1000
max_duration = "5m"
```

`arrival` 可选 `deterministic`、`poisson` 或 `gamma`。`burstiness` 只影响 gamma 到达。
`concurrencies` 是在途请求上限，也可配置为 `"unlimited"`；无上限时不能使用
`"xN"` 候选需求或 SLO 容量搜索。

```bash
uv run perf-benchmark run --config open-loop.toml
```
