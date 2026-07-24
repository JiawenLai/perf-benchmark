# Refactoring completion audit: report, logging, and result correctness

> 这是引入分类 Plugin Registry 之前的历史完成快照，不代表当前蓝图对齐状态。
> 当前已实现/未完成项见 `implementation_alignment_review.md`。

Audit date: 2026-07-22 (Asia/Shanghai)

## 1. HTML report compatibility

Status: **complete**

Evidence:

- A real report was exported from `/tmp/perf-new-no-warm/console-style-4.db` to `build/audit/refactored_openqa_report.html`.
- The refactored report and legacy `dist_20260722092012.html` were rendered to 1440×1440 local previews. Both retain the legacy visual identity: blue hero/header, white cards, blue table headings, wide centered content, and distribution sections.
- The refactored report restores and extends the old information hierarchy with:
  - environment and workload table;
  - optional model-service/hardware/software metadata table;
  - KPI overview;
  - human-readable Count/Mean/Median/Min/Max/P90/P95/P99 table;
  - bounded SQL histograms for token, latency, ITL, decode, and session distributions;
  - detailed summary, client diagnostics, effective config, and run manifest.
- A real metadata run exported an automatically generated `run_id`, `gpu=Apple-Silicon`, `gpu_num=1`, `software_info.backend=ollama`, and `hardware_info.machine=arm64` into `build/audit/refactored_openqa_metadata_report.html`.
- Request-only reports no longer display a misleading `session_success_rate=0%` KPI.
- API keys and extra-header values remain redacted; prompt and response bodies are not included.
- The template is included in package data, so wheel/packaged execution uses the same report.

Primary implementation: `perf_benchmark/results/reporting/html.py`, `perf_benchmark/results/reporting/report_template.html`, and `perf_benchmark/results/reports.py`.

## 2. Persistent and rotating debug logs

Status: **complete**

Evidence:

- Public options: `--log-file`, `--log-max-bytes`, and `--log-backup-count`.
- `RotatingFileHandler` writes the same safe DEBUG events that are visible on the terminal.
- A real two-request benchmark with a 1,200-byte limit produced:
  - `/tmp/perf-new-no-warm/rotation-audit.log`
  - `/tmp/perf-new-no-warm/rotation-audit.log.1`
  - `/tmp/perf-new-no-warm/rotation-audit.log.2`
  - `/tmp/perf-new-no-warm/rotation-audit.log.3`
- The four files contain dataset preparation and event-publish DEBUG records.
- The persisted logs contain neither prompt/response content nor `Authorization`/Bearer credentials.
- Automated coverage verifies directory creation, rotation count, DEBUG persistence, and secret/body exclusion.

Primary implementation: `perf_benchmark/cli/entrypoint.py`.

## 3. Legacy/refactored result comparison

Status: **complete**

Evidence:

- Five alternating legacy/refactored runs used the same live service, model, first two OpenQA records, concurrency, streaming mode, output-token cap, warmup setting, and request body.
- All 10 requests on each implementation succeeded.
- Every run matched exact prompt tokens `[23, 33]` and completion tokens `[16, 16]`.
- Independent recomputation from request facts produced maximum summary residuals of:
  - legacy: `7.11e-15`;
  - refactored: `1.78e-15`;
  - acceptance tolerance: `1e-9`.
- The corrected decode formula excludes the first output token and is protected by a reciprocal-TPOT test.
- Median live timing differences range from 7.85% to 16.62% in magnitude; pair-level variation is larger because the local inference service occasionally stalls. Exact request facts and formulas remain equivalent, so this is runtime variation rather than a statistics regression.
- Machine-readable and human-readable evidence is stored in:
  - `bluemap/refactoring_result_equivalence_audit.json`;
  - `bluemap/refactoring_result_equivalence_audit.md`.

## Verification gates

- Ruff: passed.
- Goal-relevant suite excluding the unrelated release-asset path checks: `451 passed, 1 skipped`.
- Production AST lines: `8488 / 8500`.
- Core + engine + application AST lines: `2102 / 2105`.
- Results package AST lines: `1188 / 1200`.
- `git diff --check`: passed.

The Helm chart path, chart name, helper namespace, release-asset tests, and documentation are consistently named `perf-benchmark`.
