# 历史时间回放模式

`historical-replay` 使用数据中的历史创建时间和完成时间，按比例缩放后回放。

```toml
[dataset]
path = "data/history.jsonl"
format = "jsonl"
adapter = "time-replay"
builder = "independent"
work_dir = "work/history"

[workload]
kind = "historical-replay"
time_scale = 0.5
max_in_flight_requests = 100
```

`time_scale = 0.5` 表示以原始时间间隔的一半进行回放；`2.0` 表示放慢到两倍间隔。

```bash
uv run perf-benchmark validate --config replay.toml
uv run perf-benchmark run --config replay.toml
```
