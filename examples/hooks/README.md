# 生命周期 Hook 观察

LifecycleNote = {mount: "hooks.lifecycle", event: "run.completed", run_id, stage, at, at_ns, status}

挂载点是 `hooks.events.run.completed` 中的 `hook: lifecycle`。`mode` 为 `background`。Host 发出 `run.completed` 时不带 payload；dispatcher 冻结 `event.to_dict()` 后把这份 snapshot 交给 Hook。Hook 复制 `run_id`、`stage`、`at`、`at_ns` 和 `data.status`，原子写成一份 JSON。`data` 里的其他键会被丢掉。

这是 `exporter.telemetry` 的观察侧对应物。Telemetry 在 Exporter Stage 把已提交的 overall 指标挂成 `TelemetryExport`。本 Hook 只记录 Host 已经发出的 `run.completed` snapshot。它不读取 ResultReader，不计算指标，不写 SQLite，不登记 Run artifact，也不发送 Stage 的 `started` / `completed` / `failed` / `cancelled`。`run.before_start` 与 `trial.before_start` 仍是仅有的 inline 改写点，而且只能改 name、metadata，以及 trial 的 request_parameters。把本 Hook 绑到这两个事件会在启动时抛错。绑到其他后台事件时，这次观察失败只记日志和 `handler_failure_count`，不改变 Run 状态。单次后台调用超过 `hooks.timeout_seconds`（默认 30 秒，本条绑定可用 `timeout_seconds` 覆盖）时，这次观察按失败记下并取消，不另计超时次数。若 Hook 吞掉取消并继续运行，再等 1 秒固定宽限（不可配置）后放弃该次调用，仍只记一次失败。放弃的调用可能仍在后台运行，并与同一 Hook 实例的下一次事件重叠。单个 worker 队列的最坏等待是队列长度 ×（`timeout_seconds` + 该宽限）；`close()` 对已退出 worker 逐个 drain，这些等待按 worker 相加。

`observe.yaml` 用仓库内 `examples/data/dataset-headers.jsonl`。先启动 `examples/scenarios/mock_server.py`，再执行：

```bash
uv run perf-benchmark run examples/hooks/observe.yaml
```

SQLite 写到 `examples/hooks/results/lifecycle-note.sqlite`。LifecycleNote 写到同目录 `lifecycle-note.json`。`output` 默认 `lifecycle.json`，相对本 YAML 目录解析，支持 `~`。唯一设置是 `output`，目标必须尚不存在。Hook 完整写好临时文件后原子新建输出，拒绝覆盖任何已有文件或符号链接，与扩展名无关；并发创建同一路径时也不会覆盖结果。重复运行时指定一个未使用的输出路径；若路径已存在，保留原文件并记录后台 Hook 失败，不改变 Run 状态。成功跑完时 `event` 为 `run.completed`，`status` 为 Host 传入的 Run 状态（正常完成时是 `succeeded`）。
