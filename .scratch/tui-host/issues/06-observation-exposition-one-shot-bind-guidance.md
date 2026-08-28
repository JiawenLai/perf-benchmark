# 06: Observation Exposition one-shot bind guidance

**What to build:** If Observation Exposition bind fails, TUI offers exactly one guided host/port step, writes it into the in-memory Definition, and retries bind once. A second failure blocks `/run`. YAML-declared host/port is respected when present. The overlay is not written to disk unless `/save`.

**Blocked by:** 02

**Status:** resolved

- [x] Omitted exposition still defaults to process-local `127.0.0.1:9108` without rewriting the Case file
- [x] First bind failure → one guide → retry; second failure cannot `/run`
- [x] No fallback to `diagnostics_json` or in-process registry
- [x] Chosen host/port is in the in-memory Definition so `/save` can persist it

## Answer

Bind probe lives in `perf_benchmark.tui.exposition`. First failure opens one `host:port` guide, writes onto in-memory `EffectiveConfig`, retries once. Second failure blocks `/run`. Tests: `tests/test_tui_exposition.py`.
