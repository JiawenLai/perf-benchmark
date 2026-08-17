# 27 — 让 Exporter/Result Sink 消费分析结果

**What to build:** 通过至少一个 Exporter 和一个 Result Sink 输出已提交 Projection/Analysis，并记录 Post-process Execution。

**Blocked by:** 25 — 实现第一条 Baseline Analyzer 垂直链路

**Status:** resolved

- [x] HTML、CSV 或 JSON 至少一种格式可导出。
- [x] Result Sink 只读取已提交 Facts/Projection/Analysis，不进入 Load Execution 热路径。
- [x] 导出记录 Plugin、版本、配置、scope、产物 hash、状态和脱敏诊断。
- [x] 导出失败可重试且不重写原始 Run Facts。
- [x] Web/headless 可以复用同一 Exporter registry。

## Implementation

`EXPORTERS` provides the built-in HTML/CSV/XLSX bindings used by both the
headless `export` command and the post-run application path. `RESULT_SINKS`
provides the MySQL delivery binding; it consumes the immutable run payload from
the committed Projection/outbox and is also used by the explicit `sync` path.
`ProjectionPostProcessor` validates the published Projection before every
Exporter or Sink operation, records plugin identity/configuration/status and a
SHA-256 artifact identity, and redacts failure diagnostics. It creates a new
execution for each retry, leaving canonical Facts untouched. Audit config now
contains scope derived from Projection metadata, so a plugin cannot forge the
scope recorded for an execution.

Evidence: `tests/test_report_exports.py`, `tests/test_result_projection_artifacts.py`,
`tests/test_sync_cli.py`, and `tests/test_results_post_run_assembly.py` cover
HTML export, independent post-processing, retry/failure behavior, immutable
Facts, MySQL sink delivery, and shared registry resolution.
