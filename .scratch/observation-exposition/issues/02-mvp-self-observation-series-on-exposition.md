# 02: MVP self-observation series on Observation Exposition

**What to build:** During measured Load Execution with Observation Exposition enabled, scraping `/metrics` shows the MVP Load Engine self-observation contract: in-flight vs max-in-flight, process RSS, dispatch lag, feed starvation, finished Attempt counters by outcome, client_healthy, and run/trial identity via info-style metrics. Series use Gauge/Counter only with low-cardinality labels (for example phase). No live TTFT/E2E histograms or formal percentiles. Sampling stays off the Attempt hot path. Result Projection formulas and delivery reports remain unchanged in authority. Optional Catalog telemetry sinks may coexist but must not invent a second vocabulary for the same signals.

**Blocked by:** 01 — Chassis Observation Exposition listen + scrape skeleton

**Status:** done

- [x] With exposition enabled, a scrape during a synthetic or harness-fed measured window includes the MVP Gauge/Counter/info series named under the `perf_benchmark_` convention.
- [x] Run/trial identity appears as info-style metrics, not as high-cardinality labels on every series.
- [x] Forbidden series are absent: live authoritative TTFT/E2E percentiles/histograms, prompt/body/secrets, Target Diagnostics / remote GPU series.
- [x] Live `client_healthy` uses the same Client Health ceiling rules as Trial-end evaluation.
- [x] Dropped or back-pressured observation samples are countable on the exposition without failing the Trial by default.
- [x] Persisted Run Facts / Result Projection bytes are not altered by dropped live samples; formula tests still prove tool gauges are not formal metric points.
- [x] Seam tests assert scrape body contract without E2E against a real model server.
