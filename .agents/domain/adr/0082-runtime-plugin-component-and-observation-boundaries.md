# Runtime, Plugin, Component, and Observation Boundaries

Status: accepted

The benchmark keeps a three-stage lifecycle: Workload Preparation, Load Execution, and Result Processing. Workload Preparation has two fixed sub-stages, Dataset Load/Normalization and Selection/Materialization; they exchange identity-bearing artifacts rather than unbounded Python collections. Dataset Load/Normalization returns a Canonical Dataset Artifact Reference plus preparation/rejection facts. Selection/Materialization returns a Selection Reference, Prepared Workload Reference, and protocol-independent Request Templates/Controls; a Protocol Plugin creates the final wire body only while executing an Attempt.

The Benchmark Chassis owns `LoadEngine.run_trial(frozen TrialInput)`, runtime state, Session/Turn scheduling, Attempt lifecycle, terminalization, bounded cleanup, and the one-way `typed command -> applied state transition -> immutable Host Event` flow. `run_trial` returns only a bounded Trial Execution Summary; authoritative per-request, Attempt, Session, and event evidence is persisted through the event flow.

Only complete user-facing capabilities are Plugins. A Workload Plugin owns a complete load mode and keeps arrival, admission, ready selection, think time, context, retry, error, and warmup Policies private. Component is a private implementation part and is never directly bound by Runtime. Plugin contracts share a lifecycle/configuration/criticality envelope, but each Typed Host Contract owns its concrete domain input/output types; untyped `object` or free-form dictionaries are not business outputs across the Host boundary.

Session and Turn are Runtime scheduling units. Output Chunk is a Protocol response-observation unit; Runtime may use it for Attempt cancellation but cannot schedule server-side generation. Web and headless processes are Run Hosts over one Run Control and execution path. Profile Packages/Bundles are packaging inputs only and never activate Profiles implicitly.

Client Health, Target Diagnostics, and Host Telemetry are separate Typed Host Contracts. They may share sampling-window primitives but retain independent provenance, availability, failure, and authority semantics. Online Observation is for progress and diagnostics; formal Console output, reports, CSV/XLSX exports, and remote delivery consume only versioned Result Projections from the single SQLite Result Store, which is both the Authoritative Fact Store and Projection store rather than a separate metrics database.

## Considered Options

- Expose Components and fine-grained scheduling Policies as Runtime-bindable Plugins. Rejected because it makes Runtime depend on private topology and gives one workload multiple independently configured failure/lifecycle boundaries.
- Treat Session, Turn, and Chunk as three peer scheduling levels. Rejected because Chunk is produced by protocol decoding and can be observed or used for cancellation, but cannot control the measured service's generation loop.
- Let each report/export path calculate metrics from raw facts or Online Observation. Rejected because it creates competing metric authorities and makes final results non-reproducible.
