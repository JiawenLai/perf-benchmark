# Runtime, Plugin, Component, and Observation Boundaries

Status: accepted

> ADR-0094 simplifies the Plugin object model; the three-stage lifecycle, private Policy boundary, and
> observation authority decisions below remain in force.

The benchmark keeps a three-stage lifecycle: Workload Preparation, Load Execution, and Result Processing. Workload Preparation has two fixed sub-stages, Dataset Load/Normalization and Selection/Materialization; they exchange identity-bearing artifacts rather than unbounded Python collections. Dataset Load/Normalization returns a Canonical Dataset Artifact Reference plus preparation/rejection facts. Selection/Materialization returns a Selection Reference, Prepared Workload Reference, and protocol-independent Request Templates/Controls; a Protocol Plugin creates the final wire body only while executing an Attempt.

The Benchmark Chassis owns `LoadEngine.run_trial(frozen TrialInput)`, runtime state, Session/Turn scheduling, Attempt lifecycle, terminalization, bounded cleanup, and the one-way `typed command -> applied state transition -> immutable Host Event` flow. `run_trial` returns only a bounded Trial Execution Summary; authoritative per-request, Attempt, Session, and event evidence is persisted through the event flow.

Only complete user-facing capabilities are Plugins. A Workload Plugin owns a complete load mode as one
configuration root and failure fate: arrival, admission, ready selection, think time, context, retry, error, and
warmup remain private to that mode and are never independently bindable Plugin Slots. Current law has the Plugin
factory compile a frozen workload plan (`WorkloadCompilation`); Chassis `LoadEngine` interprets those Policies
and runs the Trial. “Owns the mode” means configuration completeness and Slot privacy, not that Policy source
must reside under `plugins/workload/`. Component is a private implementation part and is never directly bound by
Runtime. Plugin contracts share a lifecycle/configuration/criticality envelope, but each Typed Host Contract owns
its concrete domain input/output types; untyped `object` or free-form dictionaries are not business outputs
across the Host boundary.

Session and Turn are Runtime scheduling units. Output Chunk is a Protocol response-observation unit; Runtime may use it for Attempt cancellation but cannot schedule server-side generation. Web and headless processes are Run Hosts over one Run Control and execution path. Profile Packages/Bundles are packaging inputs only and never activate Profiles implicitly.

Client Health, Target Diagnostics, and Host Telemetry are separate Typed Host Contracts. They may share sampling-window primitives but retain independent provenance, availability, failure, and authority semantics. Client Health user configuration is limited to optional process CPU/RSS ceilings; event-loop lag, dispatch lag, result-queue/FD/connector pressure, and feed starvation remain Chassis Online Observation and Trial diagnostics that surface tool self-bottlenecks rather than configurable quality gates. The execution graph injects Client Health and Host Telemetry as required Chassis providers and may attach Target Diagnostics from Chassis configuration; those Chassis injects are not Catalog-selected. Optional Catalog contracts `telemetry` and `analyzer` bind typed `TelemetryDefinition` / `AnalyzerDefinition` providers (cardinality 0..N) that extend collector sinks or emit read-only findings; they must not replace Chassis observation rules or use untyped `object` outputs. Online Observation is for progress and diagnostics; formal Console output, reports, CSV/XLSX exports, and remote delivery consume only versioned Result Projections from the single SQLite Result Store, which is both the Authoritative Fact Store and Projection store rather than a separate metrics database. How Load Engine self-observation is exposed for TUI/Grafana scraping is decided in ADR-0088.

## Considered Options

- Expose Components and fine-grained scheduling Policies as Runtime-bindable Plugins. Rejected because it makes Runtime depend on private topology and gives one workload multiple independently configured failure/lifecycle boundaries.
- Treat Session, Turn, and Chunk as three peer scheduling levels. Rejected because Chunk is produced by protocol decoding and can be observed or used for cancellation, but cannot control the measured service's generation loop.
- Let each report/export path calculate metrics from raw facts or Online Observation. Rejected because it creates competing metric authorities and makes final results non-reproducible.
