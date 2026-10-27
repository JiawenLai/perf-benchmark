# 对外可分享报告示例

`export.yaml` 在必选 console 之后追加 Exporter `shareable`。它写出一份单 Run 的 Markdown 和 HTML，不替换对内 HTML 报告，也不启动 Observation。

字段、脱敏默认、SLO 占位和变更记录见 [docs/shareable-report.md](../../docs/shareable-report.md)。

先启动 `examples/scenarios/mock_server.py`，再执行：

```bash
uv run perf-benchmark run examples/shareable/export.yaml
```

SQLite 写到 `examples/shareable/results/shareable-report.sqlite`。分享报告写到同目录 `shareable-report/report.md` 与 `shareable-report/report.html`。`output` 是目录，默认 `shareable-report`，相对本 YAML 目录解析，支持 `~`。
