# 指标 telemetry 挂载

TelemetryExport = {mount: "exporter.telemetry", run: {run_id, name, status, trial_count, session_count, turn_count}, trials: [{trial_id, name, ordinal, status, comparison: {group_id, axis_name, axis_value, axis_unit} | null, window: "overall", metrics: {<metric>: {unit, formula_version, availability, unavailable_reason, source, statistics: {<statistic>: value | null}, statistic_metadata: {<statistic>: {unit, availability, unavailable_reason, source, valid_sample_count, expected_sample_count, missing_sample_count}}}}}}]}

挂载点是 `pipeline.exporter.plugins` 中的 `plugin: telemetry`。Host 先执行必选 console，再按列表写出这份 JSON。产物登记为 `ExportOutput(kind="telemetry", format="json")`。

这与 AIPerf 把汇总挂在 profile export、GuideLLM 把指标挂在 `benchmarks.json` 的方式相同：Run 结束后从已提交结果派生，不另算公式。窗口固定为 trial `overall`。`statistics` 里不可观测的值保持 null，并保留 `availability` 与 `unavailable_reason`。

`export.yaml` 用仓库内 `examples/data/dataset-headers.jsonl`。先启动 `examples/scenarios/mock_server.py`，再执行：

```bash
uv run perf-benchmark run examples/telemetry/export.yaml
```

SQLite 写到 `examples/telemetry/results/telemetry-export.sqlite`，JSON 写到同目录 `telemetry-export.json`。`output` 默认 `telemetry.json`，相对本 YAML 目录解析，支持 `~`。唯一设置是 `output`。
