# 01: Chassis Observation Exposition listen + scrape skeleton

**What to build:** Operators can opt in to Chassis Observation Exposition. By default nothing listens. When enabled, the Load Engine process binds localhost (default port 9108, overridable) and serves `GET /metrics` as valid Prometheus/OpenMetrics text so a scraper (curl, later observe/Grafana) has a real endpoint—even if only registry/bootstrap series exist in this slice. Catalog telemetry plugins do not own this listener. Existing Definitions without exposition config keep previous behavior.

**Blocked by:** None (can start immediately)

**Status:** done

- [x] Exposition is disabled by default; no scrape port is opened without explicit configuration.
- [x] When enabled, default bind is localhost and the documented default port is used unless overridden.
- [x] `GET /metrics` returns Prometheus/OpenMetrics-compatible text with a standard content type.
- [x] Bind failure is visible to the operator (clear error or diagnostic); it does not silently pretend exposition is up.
- [x] Chassis owns the registry and HTTP surface; a Catalog Telemetry Plugin is not required to enable exposition and cannot be the sole owner of `/metrics`.
- [x] Seam tests cover default-off and enabled scrape without requiring a real inference server.
- [x] Operator-facing notes state that this is diagnostic Observation Exposition, not Result Projection authority.
