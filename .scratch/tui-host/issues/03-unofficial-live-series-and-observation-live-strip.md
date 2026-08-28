# 03: Unofficial Live Series and observation live strip

**What to build:** During RUNNING, the live strip shows self-observation charts/tables from Observation Exposition scrape only, plus unofficial TTFT / TPOT / decode-throughput arithmetic-mean curves from a Chassis in-memory Unofficial Live Series. Series are labeled unofficial, discarded when that Trial's Load Execution ends, and never appear in the Result Store, Result Projection, export, sync, or Run Provenance. Transcript freeze of the unofficial snapshot is display-only. Live percentiles are forbidden. Unofficial AM is not published on `/metrics`.

**Blocked by:** 02

**Status:** resolved

- [x] Live self-observation values change only when the scrape body changes
- [x] TTFT / TPOT / decode charts are arithmetic means, labeled unofficial; no live Pxx
- [x] Chassis memory ring is empty after Trial terminal; Result Store / Projection contain no unofficial series
- [x] TUI does not import the in-process metrics reducer or treat `diagnostics_json` as the self-observation feed
- [x] Tests cover seam 2 (session + scrape fixture) and prove absence from official artifacts

## Answer

During RUNNING, `LiveStrip` scrapes Observation Exposition for self-observation (missing gauges stay `unavailable`) and charts unofficial AM from `UnofficialLiveSeries.active().snapshot()`. A decoy `perf_benchmark_ttft` on `/metrics` is ignored. Chassis discards the ring at Trial end. Tests: `tests/test_tui_live.py`.
