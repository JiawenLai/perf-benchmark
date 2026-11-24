# 可观测性与诊断

从正式结果定位异常，再查看请求、Trace、服务与设备证据。

## 正式结果与诊断

先用 ResultReader 提供的 SQLite 或封存 Parquet 结果核对 Trial、窗口、失败和 Attempt。Observer 独立读取已提交的事实，将诊断导出到 Prometheus 和 OTLP。Grafana 的直方图估计分位数和 SQLite 正式分位数各有自己的计算方式。

## 启用 Observation

安装 `observation` extra，在 Run YAML 的 `observation` 打开 `enabled` 并填写诊断目标和 OTLP 接收端。独立观察已有结果时使用下面的 observe 配置。

[ollama.yaml](../../examples/observation/ollama.yaml "预览 YAML")

[observe.yaml](../../examples/observation/observe.yaml "预览 YAML")

## Trace 模式

支持 `benchmark`、`observe`、`debug`。在 observe / debug 模式中，每个执行过的 Turn 有一个 Trace，重试是其独立 Attempt Span。可选证据取决于是否接入服务端与采集器。

在交互终端可用 `uv run --extra observation perf-benchmark run <run.yaml> --tui` 查看运行预览。

## 在工作台定位请求

从任务结果选择 Trial、窗口或时间范围，再进入请求明细和 Trace。切换到资源诊断查看服务、设备与压测工具趋势。下面三张图片用于辨认页面中的结果、请求与诊断区域。

![工作台 Run 结果总览截图](../../frontend/src/docs-site/assets/workbench-overview.png "工作台 · Run 结果总览")

测试结果页用合成样本展示成功、失败与取消后的部分结果。

![请求详情与执行记录截图](../../frontend/src/docs-site/assets/workbench-request.png "工作台 · 请求详情与执行记录")

请求列表用合成样本展示每条请求的状态、计时和不可用原因。

![诊断平台未连接状态截图](../../frontend/src/docs-site/assets/workbench-diagnostics.png "工作台 · 诊断平台未连接状态")

资源诊断页用合成样本展示采集状态及诊断分类。

## GPU / NPU 诊断

`observation.targets.gpu` 可配置 DCGM 或昇腾 NPU Exporter。工作台按实例和设备编号选卡。昇腾支持 AI Core 利用率、HBM 已用容量和功耗。来源缺测或序列冲突时，界面保留原因。

见[昇腾配置与单位](../observation.md#ascend-npu-exporter)，以及[工作台操作与保留期](../workbench.md)。

## 重新观察结果

```bash
uv run --extra observation perf-benchmark observe /absolute/results/run.sqlite \
  --config examples/observation/observe.yaml
```

正式任务的 SQLite、请求明细与诊断日志在符合清理条件时保留七天。封存汇总仍可读取。任务详情显示已有结果和可访问的日志范围。
