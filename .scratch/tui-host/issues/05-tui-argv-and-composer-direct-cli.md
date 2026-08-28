# 05: TUI argv and composer speak contract-path Direct CLI

**What to build:** `perf-benchmark tui` process argv and composer `/perf-benchmark …` use the same contract-path Direct CLI language as `run`. Tab completes `/command` and contract-path flags from the selected Plugin Configuration Schema. `--dataset-profile` and `--concurrency 8,16,32` are rejected.

**Blocked by:** 01, 02

**Status:** resolved

- [x] `tui --workload.concurrency=…` and composer `/perf-benchmark --protocol.base-url=…` compile identically to `run`
- [x] Tab completion is schema-driven after Plugin identity is known
- [x] Private TUI convenience flags that are not contract-path Direct CLI are gone
- [x] Tests reuse seam 1 overlays plus seam 2 composer/argv session cases

## Answer

`tui` argv and `/perf-benchmark` share `split_direct_cli_argv` / `load_effective_config` with `run`. Tab completes `/command` and, after Plugin identity, contract-path flags from the selected Plugin Configuration Schema. Tests: `tests/test_tui_direct_cli.py`.
