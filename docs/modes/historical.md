# 历史时间回放模式

`historical` 使用数据中的历史创建时间，按比例缩放后回放。Application 会把配置冻结为
Trial input，并统一调用 `LoadEngine.run_trial(...)`。每条 eligible record 相对于第一条记录
形成 absolute due offset，相同时间按 prepared order 保持稳定。

```toml
[trials]
kind = "historical"
concurrencies = [100]
time_scale = 0.5
measured_candidates_count = 1000
```

回放间隔按 `历史间隔 / time_scale` 计算：`2.0` 表示 2 倍速，`0.5` 表示半速。
`concurrencies` 限制回放期间的在途请求；历史时间语义由调度策略直接消费。

```bash
uv run perf-benchmark run --config historical.toml
```
