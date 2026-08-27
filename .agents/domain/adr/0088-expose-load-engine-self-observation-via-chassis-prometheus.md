# Expose Load Engine Self-Observation via Chassis Prometheus Scraping

Status: accepted

Online Observation of the Load Engine process (in-flight depth, lag, RSS, feed pressure, completion counters, client health) must leave the process through one Chassis-owned Prometheus/OpenMetrics HTTP exposition (opt-in, default bind `127.0.0.1`, suggested port `9108`). The TUI scrapes that `/metrics` surface rather than reading the in-process registry or treating `diagnostics_json` as the primary live feed; Grafana later scrapes the same surface. Series use only Gauge and Counter plus low-cardinality labels (for example `phase`); run/trial identity is published as info-style metrics, not as high-cardinality labels. Live histograms or formal TTFT/E2E percentiles are forbidden on this plane—authoritative test results remain Result Projections over persisted facts. Catalog `telemetry` plugins may add extra sinks but must not own or replace the Chassis registry or exposition. This extends ADR-0082’s diagnostic authority without creating a second metric authority.

## Considered Options

- TUI reads the in-process registry (or `OnlineObservation` / `diagnostics_json`) while Prometheus uses a parallel sink. Rejected because it forks two live contracts and re-couples the TUI to Chassis internals.
- Catalog `telemetry` plugin owns `/metrics`. Rejected because Client Health, Host Telemetry, and Online Observation are Chassis-injected; turning exposition off with a plugin would erase required self-observation capability.
- Default-on public bind (`0.0.0.0`) and rich live percentiles for “Grafana-like” UX. Rejected for shared-host safety and because live percentiles compete with Result Projection authority.
- Pushgateway-only export for short jobs. Rejected for continuous in-trial TUI watching.

## Consequences

- Enabling exposition is explicit configuration; TUI startup should fail clearly when the scrape endpoint is not enabled.
- Existing `prometheus-telemetry` remains an optional extra sink; documentation must state Chassis exposition is the primary path and must not invent a second metric-name vocabulary.
- Target service `/metrics`, remote GPU/DCGM, and formal report metrics stay on other planes and are out of scope for this decision.
