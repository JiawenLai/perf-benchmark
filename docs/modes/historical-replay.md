# 历史时间回放模式

`historical-replay` 使用数据中的历史创建时间和完成时间，按比例缩放后回放。

Application 会把配置冻结为 Trial input，并统一调用 `LoadEngine.run_trial(...)`。每条 eligible record
相对于第一条记录形成 absolute due offset；同一 tick 的 Attempt completion 先于到期历史记录，
相同时间按 prepared order 保持稳定。

```toml
[dataset]
path = "data/history.jsonl"
work_dir = "work/history"
[dataset.reader]
kind = "jsonl"
[dataset.adapter]
kind = "openai-messages"

[selection.orderer]
kind = "historical-start-time"

[workload]
kind = "historical-replay"
time_scale = 0.5
max_in_flight_requests = 100
```

回放间隔按 `历史间隔 / time_scale` 计算：`2.0` 表示 2 倍速，`0.5` 表示半速。每条记录都从
第一条 eligible record 的时间计算 absolute due offset，不会把前一次调度延迟累计到后续记录。

```bash
uv run perf-benchmark validate --config replay.toml
uv run perf-benchmark run --config replay.toml
```
