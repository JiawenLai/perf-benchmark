# 03: Scrape-only observe presenter MVP for Observation Exposition

**What to build:** Operators get a read-only scrape presenter (`perf-benchmark observe`) that watches Load Engine self-observation by HTTP-scraping Chassis `/metrics` only. The MVP panel shows in-flight vs max-in-flight, process RSS, dispatch lag, feed starvation, finished counters, client_healthy, and trial identity from info metrics. If exposition is disabled or unreachable, `observe` refuses with a clear operator message. The presenter must not use the in-process registry or `diagnostics_json` as its primary live source. Headless Rich progress may continue to coexist; Grafana remains out of scope but can later scrape the same URL. (A full Textual TUI can replace this thin presenter later without changing the scrape contract.)

**Blocked by:** 02 — MVP self-observation series on Observation Exposition

**Status:** done

- [x] `observe` startup requires Exposition enabled; disabled/unreachable endpoint yields an explicit operator-facing failure (no empty fake dashboard from internal state).
- [x] Presenter renders the MVP field set by parsing scraped Prometheus/OpenMetrics text, not by calling private registry APIs or treating Trial diagnostics as the live bus.
- [x] Unavailable optional gauges display as `n/a` rather than fabricated zeros where the scrape marks them absent.
- [x] Refresh is bounded (`--interval`); the presenter is read-only and cannot mutate Load Execution.
- [x] Tests drive the scrape helper against a real Chassis listener and still treat Observation Exposition as the single primary seam.
- [x] Brief operator docs describe how to enable exposition and point `observe` at the scrape URL.
