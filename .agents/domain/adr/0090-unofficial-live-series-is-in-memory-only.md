---
status: accepted
---

# Unofficial Live Series is an in-memory TUI chart, not Exposition or Projection

TUI Host may chart in-trial arithmetic means for Metric Catalog samples `ttft`, `tpot`, and decode throughput. Those points are Unofficial Live Series: a Chassis in-memory ring, labeled unofficial, discarded when that Trial's Load Execution ends, and never Persisted Run Facts, Result Projection, export, sync, Run Provenance, or Observation Exposition series. Live percentiles remain forbidden. Self-observation charts continue to scrape Chassis `/metrics` only (ADR-0088). TUI auto-enables localhost exposition for the process when the Definition omits it; a bind failure is guided once, then `/run` is blocked rather than falling back to `diagnostics_json`.

## Considered Options

- Publish unofficial AM gauges on Observation Exposition. Rejected: Grafana would treat them as the same plane as tool health and compete with Result Projection authority.
- Recompute rolling means in TUI from `request_results`. Rejected: readers must not derive even unofficial series by replaying raw facts.
- Persist a drop-after-trial SQLite table. Rejected: a crash window would leak unofficial points into the Result Store.

## Consequences

- Formal Load / Latency / Ops matrices appear only after Projection Execution and may disagree with the last unofficial AM point.
- ADR-0088's "TUI fails if exposition is disabled" is refined: TUI Host may inject a process-local default bind; it still must not scrape a second live protocol.
