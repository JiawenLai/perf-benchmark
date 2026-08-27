# Observation Exposition (Chassis Self-Observation Scrape + TUI)

Status: ready-for-agent
Triage: ready-for-agent

## Problem Statement

As a benchmark operator, I can run Load Execution but cannot reliably watch whether **perf-benchmark itself** is the bottleneck while the Trial is in flight. Chassis already samples Online Observation signals (in-flight, lag, RSS, feed pressure, client health, and related counters), but there is no **standard, scrapeable Observation Exposition** for a TUI (and later Grafana) to consume. Existing in-memory Prometheus sink text and Trial-end `diagnostics_json` are not a durable live contract: a TUI that reads Chassis internals or diagnostics forks a second live path, and formal Result Projection must not be polluted with tool-resource “live p99” curves.

I need opt-in, Chassis-owned Prometheus/OpenMetrics `/metrics` for the Load Engine process only, a TUI that scrapes only that surface, and a clear wall against treating that plane as authoritative test results (ADR-0082, ADR-0088).

## Solution

Introduce Chassis **Observation Exposition**: an opt-in HTTP scrape endpoint (default bind `127.0.0.1`, suggested port `9108`) that publishes Load Engine process Online Observation as Prometheus/OpenMetrics **Gauge** and **Counter** series (plus info-style identity metrics). A first-party TUI scrapes that `/metrics` URL only—never the in-process registry and never `diagnostics_json` as the primary live feed. Grafana may later scrape the same URL without a second vocabulary.

MVP TUI fields (v1): in-flight vs max-in-flight, process RSS, dispatch lag, feed starvation, finished-request counters, `client_healthy`, and trial identity info. Broader Online Observation fields already sampled may land on the exposition in P1 without changing authority rules. No live TTFT/E2E histograms or formal percentiles on this plane. Catalog `telemetry` plugins remain optional extra sinks and must not own exposition. Formal Console/HTML/CSV/XLSX and qualification continue to read only versioned Result Projections.

This supersedes the earlier “no dedicated metrics HTTP process” stance in `.scratch/tool-self-observation-surfacing/spec.md` for the exposition path; that prior work remains valid for headless Rich progress and sink attachment, but live external readers now standardize on Observation Exposition per ADR-0088.

## User Stories

1. As a benchmark operator, I want an opt-in Chassis `/metrics` endpoint, so that I can scrape Load Engine self-observation with any Prometheus-compatible client.
2. As a benchmark operator, I want exposition disabled by default, so that shared hosts do not expose a port unless I ask.
3. As a benchmark operator, I want the default bind address to be localhost, so that remote scrape is an explicit choice.
4. As a benchmark operator, I want a documented default port when exposition is enabled, so that TUI and local Prometheus share one URL convention.
5. As a benchmark operator, I want to override bind address and port in configuration, so that lab networks can scrape from another host when I allow it.
6. As a benchmark operator, I want enabling exposition to fail fast on bind conflicts, so that I know the live surface is not actually up.
7. As a benchmark operator, I want `GET /metrics` to return Prometheus/OpenMetrics text, so that I am not locked to a proprietary live protocol.
8. As a benchmark operator, I want series names prefixed consistently, so that dashboards and the TUI share one vocabulary.
9. As a benchmark operator, I want Gauge series for in-flight Attempts, so that I can see client occupancy.
10. As a benchmark operator, I want Gauge series for frozen max-in-flight, so that I can compare occupancy to the Trial bound.
11. As a benchmark operator, I want Gauge series for process RSS bytes, so that I can see client memory growth during the Trial.
12. As a benchmark operator, I want Gauge series for dispatch lag, so that I can see client-side scheduling delay.
13. As a benchmark operator, I want Gauge series for feed starvation, so that I can see Prepared Workload feed pressure.
14. As a benchmark operator, I want Counter series for finished Attempts by outcome, so that I can see completion rate without opening the Result Store.
15. As a benchmark operator, I want Gauge (or 0/1) for `client_healthy`, so that live health matches Client Health rules.
16. As a benchmark operator, I want info-style metrics carrying run and trial identity, so that scrapers know which Trial they are watching without high-cardinality labels.
17. As a benchmark operator, I want only low-cardinality labels such as phase on business series, so that long Runs do not explode series cardinality.
18. As a benchmark operator, I want warmup versus measured phase distinguishable on the exposition, so that warmup pressure is not mistaken for measured load.
19. As a benchmark operator, I want no live TTFT/E2E histogram or percentile series on this plane, so that I cannot confuse tool observation with Result Projection authority.
20. As a benchmark operator, I want no prompt, response body, API key, or credential material on `/metrics`, so that scraping cannot leak workload content.
21. As a benchmark operator, I want dropped or back-pressured observation samples counted, so that I can see when the diagnostic plane lost data.
22. As a benchmark operator, I want exposition to stop cleanly when the Run or Trial ends, so that stale scrapes do not look live.
23. As a benchmark operator, I want a TUI that scrapes only `/metrics`, so that the TUI and future Grafana share one contract.
24. As a benchmark operator, I want the TUI to refuse to start with a clear error when exposition is disabled, so that I am not silently shown empty or internal state.
25. As a benchmark operator, I want the TUI MVP to show in-flight versus max-in-flight, so that I can see 打流 occupancy at a glance.
26. As a benchmark operator, I want the TUI MVP to show process RSS, so that I can spot client memory blow-ups.
27. As a benchmark operator, I want the TUI MVP to show dispatch lag, so that I can spot client scheduling saturation.
28. As a benchmark operator, I want the TUI MVP to show feed starvation, so that I can spot feed-limited Runs.
29. As a benchmark operator, I want the TUI MVP to show finished counters / rate derived from counters, so that I can see progress without formal reports.
30. As a benchmark operator, I want the TUI MVP to show `client_healthy`, so that I can react before Trial-end qualification.
31. As a benchmark operator, I want the TUI MVP to show trial identity from info metrics, so that sweeps do not mix Trials visually.
32. As a benchmark operator, I want the TUI to refresh on a bounded interval, so that scrape load stays small.
33. As a benchmark operator, I want unavailable gauges rendered as unavailable rather than zero, so that missing FD limits are not faked.
34. As a benchmark operator, I want the TUI to remain read-only, so that watching cannot mutate Load Execution.
35. As a benchmark operator, I want headless `run` to keep working without the TUI, so that CI does not require a terminal dashboard.
36. As a Host maintainer, I want the metric registry and HTTP server owned by Chassis, so that Catalog telemetry plugins cannot turn off required self-observation capability by absence.
37. As a Host maintainer, I want existing Online Observation / Host Telemetry / Client Health sampling to feed the Chassis registry, so that we do not invent a third sampler.
38. As a Host maintainer, I want sampling and exposition updates off the Attempt hot path, so that observing the client cannot inflate authoritative Attempt timings.
39. As a Host maintainer, I want Catalog `prometheus-telemetry` to remain an optional extra sink, so that existing activations do not break while Chassis exposition is the primary path.
40. As a Host maintainer, I want extra sinks forbidden from defining a second conflicting metric-name vocabulary for the same signals, so that operators are not taught two languages.
41. As a Host maintainer, I want bind failures and scrape handler errors not to fail the Trial by default, except when the operator explicitly required exposition for the TUI session, so that best-effort observation cannot take down Load Execution unexpectedly.
42. As a quality owner, I want live `client_healthy` to use the same Client Health ceilings as Trial-end evaluation, so that live and durable health do not disagree on rules.
43. As a quality owner, I want Trial-end diagnostics and Result Projection qualification unchanged in meaning, so that exposition is additive diagnostics only.
44. As a results consumer, I want Result Projection formulas unchanged, so that RSS, lag, and tool counters never become formal latency/throughput metric points.
45. As a results consumer, I want Console/HTML/CSV/XLSX and remote sinks to keep reading only versioned Result Projections, so that Online Observation cannot become a second report authority.
46. As an adaptive-run owner, I want adaptive planning to keep waiting for Result Projection, so that live RSS or lag cannot steer the next Sweep Point.
47. As a protocol owner, I want Target Diagnostics left out of this exposition, so that inference-service `/metrics` deltas are not mixed into tool self-observation.
48. As a protocol owner, I want remote GPU/DCGM and node_exporter out of this exposition, so that Load Engine self-observation is not confused with measured-service hardware facts.
49. As a Grafana user (later), I want to scrape the same Chassis `/metrics` URL, so that I do not need a TUI-private bridge.
50. As a Grafana user (later), I want dashboard JSON to use the same series names as the TUI MVP, so that panels and the terminal agree.
51. As a configuration author, I want a single clear configuration surface to enable exposition (listen/bind/port), so that I do not activate a Catalog plugin just to get `/metrics`.
52. As a configuration author, I want existing Definitions without exposition config to keep their previous behavior, so that upgrades are non-breaking.
53. As a Plugin author, I want no new user-selectable Plugin Slot required for Observation Exposition, so that Chassis injects remain Chassis injects.
54. As a Plugin author, I want Telemetry Plugin docs to say they must not own Observation Exposition, so that future plugins do not re-litigate ADR-0088.
55. As a security owner, I want localhost-default bind, so that accidental LAN exposure is hard.
56. As a security owner, I want documentation that changing bind to all interfaces is an explicit ops choice, so that risk is visible.
57. As a reproducibility owner, I want dropped live samples never to change Persisted Run Facts or Result Projection bytes, so that replays stay stable.
58. As a code-size owner, I want this work to deepen Chassis observation/exposition rather than grow results formula packages, so that package budgets stay honest.
59. As a code-size owner, I want one scrape contract rather than parallel live buses, so that Web and TUI adapters do not multiply seams.
60. As a docs reader, I want ADR-0088 and the Observation Exposition glossary term to match shipped behavior, so that agents and humans share vocabulary.
61. As a migration owner relative to tool-self-observation-surfacing, I want Rich progress to remain allowed to read Online Observation envelopes, so that headless operators are not forced onto the TUI.
62. As a migration owner, I want external live readers (TUI/Grafana) required to use Observation Exposition, so that we do not keep a forever dual live contract for external tools.
63. As an operator running session workloads, I want in-flight to mean Attempt occupancy, so that I do not confuse it with active Session count.
64. As an operator on a machine without optional samplers, I want missing optional gauges marked unavailable, so that the TUI still shows the rest.
65. As a test author, I want to assert scrape body contents without starting a full inference E2E, so that CI stays cheap.
66. As a release owner, I want enabling exposition in examples to be clearly optional, so that quickstart stays simple.
67. As an on-call operator, I want finished counters to include failure/cancel outcomes, so that error storms are visible live.
68. As an on-call operator, I want phase labels on series where needed, so that warmup scrapes are filterable.
69. As a platform integrator, I want standard Content-Type for exposition, so that Prometheus and other scrapers accept the endpoint without custom parsers.
70. As a future OTel adopter, I want this Prometheus exposition to remain the v1 contract, so that OTLP can be added later without blocking TUI.

## Implementation Decisions

- Domain terms: Online Observation, Observation Exposition, Client Health, Host Telemetry, Telemetry Plugin, Result Projection. Authority: diagnostic only (ADR-0082, ADR-0088).
- Chassis owns the metric registry and the opt-in HTTP Observation Exposition. Catalog Telemetry Plugins may attach extra sinks only; they must not replace Chassis exposition.
- Configuration: exposition default off; when enabled, default bind localhost and suggested port `9108`; bind/port overridable. TUI requires exposition enabled and fails clearly otherwise.
- Wire format: Prometheus text / OpenMetrics via standard client exposition. Metric name prefix `perf_benchmark_`. Business series: Gauge + Counter only; identity via info-style metrics; low-cardinality labels only (e.g. `phase`). Forbidden: `run_id`/`trial_id` as high-cardinality labels on every series; live formal TTFT/E2E histograms/percentiles; target-service or DCGM series on this plane.
- MVP series for TUI v1: in-flight, max-in-flight, process RSS, dispatch lag, feed starvation, finished totals by outcome, client_healthy, trial/run info. Additional Online Observation fields already defined may be added to exposition without expanding MVP TUI panels in the same slice.
- Data path: existing Host Events / Online Observation / Host Telemetry / Client Health sampling update Chassis registry off the Attempt hot path; `GET /metrics` renders registry; TUI HTTP-scrapes localhost exposition only.
- Headless Rich progress may continue using Online Observation envelopes (prior surfacing work). External interactive watchers standardize on Observation Exposition.
- Result Store, formulas, projections, delivery exporters/reporters/sinks, and adaptive planning remain unchanged in authority and inputs.
- Do not add a metrics database. Do not treat SQLite as a timeseries store for this feature.
- Package focus: deepen Chassis observation/exposition and a thin TUI scrape UI; do not grow results formula surfaces for tool gauges.

## Testing Decisions

A good test asserts **external Observation Exposition behavior**: configuration defaults, bind/listen, scrape response contract (names, types, labels/cardinality rules, absence of forbidden series), TUI behavior when exposition is off/on, and non-interference with Result Projection authority. Tests must not assert private thread names, sleep intervals, registry implementation class names, or SQL layout.

**Primary seam (one): Observation Exposition**

Drive the Chassis opt-in scrape surface as the highest operator-visible contract:

1. With exposition disabled, no listener / TUI fails with an explicit operator message.
2. With exposition enabled on localhost, `GET /metrics` returns Prometheus/OpenMetrics text containing the MVP Gauge/Counter/info contract for a synthetic measured window (or harness-fed observation updates), including run/trial identity via info metrics and low-cardinality labels only.
3. Assert forbidden content is absent: formal live percentile/histogram series for TTFT/E2E, prompt/body secrets, target-diagnostics series.
4. TUI (or the thinnest scrape-backed presenter under test) renders MVP fields **only** from a scraped body (can use a local exposition fixture server or the real Chassis listener)—not from injecting `diagnostics_json` or calling private registry APIs.
5. Regression: existing Result Projection / formula tests continue to prove tool-resource gauges are not formal metric points; Client Health rule tests remain the single threshold interpreter.

Do not add a second primary seam for in-process registry reads. Do not require real GPU, DCGM, or inference-server E2E for this feature.

Prior art: telemetry collector/sink/`render()` tests; health-diagnostics Client Health tests; observation plugin wiring tests; console progress snapshot tests (for non-interference / coexistence with headless Rich); import-boundary and code-size gates.

## Out of Scope

- Grafana dashboards, Prometheus server docker-compose, and deep links (consumers of the same scrape later)
- OTLP Metrics export
- Target Diagnostics / measured-service `/metrics` continuous scrape
- Remote GPU DCGM / node_exporter integration
- Live authoritative TTFT/E2E percentiles or any second Result Projection authority
- Replacing headless Rich progress (may coexist)
- Catalog-selected ownership of Observation Exposition
- New formal report formulas, schema bumps for tool gauges as performance points
- Nsight/NCU profile Trials
- Multi-process worker aggregation of exposition
- Web control-plane redesign beyond optional future scrape of the same endpoint

## Further Notes

- Issue tracker for this repo is local Markdown under `.scratch/` (not GitHub Issues).
- Related prior spec: `.scratch/tool-self-observation-surfacing/spec.md` (Rich + sink attachment). This spec is the ADR-0088 exposition + TUI path.
- Glossary: Observation Exposition in `.agents/domain/CONTEXT.md`; decision record ADR-0088.
- Confirmed test seam: single primary seam on Chassis Observation Exposition scrape (+ TUI as scrape consumer of that seam only).
