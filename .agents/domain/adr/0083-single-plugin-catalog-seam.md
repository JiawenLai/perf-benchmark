---
status: superseded
superseded_by: ADR-0094
---

# Single Plugin Catalog seam

> This ADR is authoritative over the dual PluginRegistry / fine-grained Policy Plugin era (later-wins). Older Slot/Policy-as-Plugin prose is obsolete without separate superseded files for every historical mention.

The benchmark carried two plugin systems — a category-based `PluginRegistry` (`core/plugins.py`) and a
contract-based `IndependentPluginCatalog` (`plugin_catalog.py`) — bridged by hand in `_workload_binding()`, plus
~15 further `PluginRegistry` instances that exposed private Policies and Components (arrival, admission,
think-time, middleware, response observers, trial/warmup planners) as though they were Host Contracts, in
violation of ADR-0079 and ADR-0082.

We delete the `PluginRegistry` / `PluginSpec` / `PluginBinding` / `PluginManifest` types and make
`IndependentPluginCatalog` the single seam. Real Plugins (Protocol, Exporter, Reporter, Result Sink) migrate to
`PluginDescriptor` + entry-point registration with typed Host Contracts; private Policies/Components become plain
functions composed inside their owning Workload or Protocol Plugin. The Workload Plugin returns a typed frozen
plan; the fixed Chassis builds its own trial/warmup planners.

## Considered Options

- Keep a slimmed internal `PluginRegistry` for policy dispatch only. Rejected: it keeps the
  "everything-is-a-Plugin" shape and a second seam future code can mistake for a Host Contract.
- Migrate Protocol now, defer the delivery registries. Rejected: leaves the dual system half in place.

## Consequences

- `core/plugins.py` shrinks to the `copy_value` deep-freeze utility, moved to a util module.
- Delivery Host Contracts (`exporter`, `reporter`, `result-sink`) become typed as a byproduct of the migration.
  Catalog contracts `telemetry` and `analyzer` publish typed `TelemetryDefinition` / `AnalyzerDefinition`
  providers (optional 0..N); Chassis observation contracts `client-health` / `host-telemetry` /
  `target-diagnostics` remain separate required or Chassis-configured injects.
