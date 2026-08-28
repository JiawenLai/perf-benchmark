# 02: TUI Host tracer — YAML in, real Trial out

**What to build:** `perf-benchmark tui --config` (and `--set`) opens a TUI Host session. Composer `/run` / `/abort` drive in-process Headless Run Service. Preparation lifecycle cues are real. There is no mock Trial. SUMMARY tables come from Result Projection. If YAML omits Observation Exposition, the process overlays `127.0.0.1:9108`; bind failure is a hard error in this ticket (one-shot guidance is ticket 06). A `console-reporter` Activation does not paint a second Rich progress UI. No TTY fails closed. Bad YAML stays inside TUI.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] `tui` subcommand exists; `run` / `web` unchanged
- [x] No TTY → `tui` fails with input/validation; does not become headless `run`
- [x] `--config` / `--set` reach READY; `/run` goes PREPARING → RUNNING → SUMMARY without mock ticks
- [x] Load Execution uses Headless Run Service on the TUI asyncio loop
- [x] INFO logs stay out of the transcript; lifecycle cues are structured
- [x] Formal matrices after Projection only; TUI session does not double Rich progress
- [x] Tests live at the TUI Host session seam (Textual `run_test`, injected Run Host / scrape fixture)

## Answer

`perf-benchmark tui` is wired in `runtime.py`. `BenchTui` drives Headless Run Service. Tests: `tests/test_tui_host.py`.
