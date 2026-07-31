# 固定并发模式

`fixed-concurrency` 是闭环压测：一个请求完成后才补入下一个请求。

Application 会把配置冻结为 Trial input，并统一调用 `LoadEngine.run_trial(...)`。该模式由容量补位
驱动，不会产生 Permit；Attempt completion 在同 tick 的新 input admission 之前处理，并发始终不
超过 `concurrency`。

## 配置

```toml
[dataset]
path = "data/chat.jsonl"
work_dir = "work"
[dataset.reader]
kind = "jsonl"
[dataset.adapter]
kind = "openai-messages"

[workload]
kind = "fixed-concurrency"
concurrency = 8
duration_s = 120
on_exhaustion = "stop"
drain_timeout_s = 60
```

| 字段 | 类型 | 默认值 | 说明 |
|---|---|---:|---|
| `concurrency` | 正整数 | 必填 | 目标并发数 |
| `duration_s` | 正数/null | `null` | 运行时长；省略时直到数据耗尽 |
| `on_exhaustion` | `stop`/`cycle` | `stop` | 数据耗尽后的行为 |
| `drain_timeout_s` | 正数 | `60` | 停止发新请求后的排空时间 |

`cycle` 必须同时配置有限的 `duration_s`。

## 启动

```bash
uv run perf-benchmark validate --config fixed.toml
uv run perf-benchmark run --config fixed.toml
uv run perf-benchmark run --config fixed.toml --set workload.concurrency=16
```

适用于固定并发对比和 `trials.kind="sweep"`。Sweep 当前只支持此模式。
