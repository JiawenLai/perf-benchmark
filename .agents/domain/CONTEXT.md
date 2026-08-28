# Performance Benchmarking Context

This context describes reproducible LLM inference workloads and the facts produced while executing
them. Its language separates workload demand, physical execution, admission, and later reporting.

## Language

**Benchmark Chassis**:
The fixed platform semantics shared by every benchmark, including lifecycle and state invariants, frozen
provenance, allocation safety, controlled scheduling, durable facts, resource bounds, and Plugin hosting.
It coordinates replaceable capabilities but is not itself decomposed into Plugins.
_Avoid_: Everything-is-a-Plugin core, default Plugin bundle, replaceable experiment semantics

**Plugin**:
An independently deployable, selectable, versioned in-process capability that owns one complete user-facing
responsibility behind a stable Host contract. Independence means one configuration root, no concrete
Plugin-to-Plugin dependency, and handoff only through Chassis-owned Typed Host Contracts, artifacts, or Host
Events—not that every executable line must live under `perf_benchmark/plugins/`. A Plugin may depend on stable
Host Contracts, but never imports, resolves, or declares a dependency on another concrete Plugin. A Plugin's
factory typically compiles Activation config into a Host Contract; Chassis Modules may interpret and execute that
contract (Dataset Normalizers, Workload scheduling Policies, report renderers). Protocol Plugins are the main
exception that also own substantial wire runtime code under the plugin package. A Plugin may contain private
Policies and Components, but activating it never requires the user or Host to select another concrete Plugin
implementation. Its boundary follows one user capability, one configuration root, one lifecycle, and one failure
fate; it may implement multiple Host Contracts only while all four remain inseparable.
_Avoid_: Hook implementation, internal strategy, partial feature plugin, concrete plugin dependency,
requirement that runtime logic physically reside only under `plugins/`

**Plugin Catalog**:
The process-start registry of statically discoverable Plugin definitions and their minimal manifests. It is
frozen after application bootstrap and changes only when the service restarts; it provides no hot installation,
unload, permission sandbox, or external-process runtime.
_Avoid_: Dynamic Plugin manager, marketplace, hot-reload registry, permission broker

**Plugin Package**:
One installable Python distribution that publishes one or more independently identifiable Plugins through the
startup discovery contract. Every published Plugin still has one identity, configuration root, lifecycle, and
failure fate; any distribution may bundle those identities for maintenance while every Plugin uses the same
runtime contracts and conformance rules.
_Avoid_: Runtime Plugin bundle, implicit activation, bundle-level Plugin identity, official Plugin, third-party Plugin

**Plugin Source Directory**:
The chassis-owned `perf_benchmark/plugins/{dataset,workload,protocol,selection,delivery,loader,observation}`
tree that groups Plugin registration and factories. Directory grouping is a maintenance and packaging choice,
not a runtime composition boundary; the Catalog still validates and binds each Activation independently.
Built-in Dataset Plugins need not use one subdirectory per Profile: `plugins/dataset/registry.py` may emit one
descriptor per Chassis `ProfileDefinition` while Normalizer code stays in the Chassis Profile catalog.
_Avoid_: Official Plugin directory, Plugin category, shared runtime component, hidden Plugin dependency,
one-directory-per-Plugin as a runtime rule

**Plugin Identity**:
The canonical string identity of one installed Plugin (for example `openai-chat` or
`fixed-concurrency`). Identities are unique within one Catalog. There is no `builtin/`
resolve alias; callers must use the canonical Plugin id.
_Avoid_: Official Plugin, privileged Plugin, implicit Plugin, default Plugin, Plugin namespace category

**Typed Host Contract**:
A Chassis-owned Python Protocol or ABC with a canonical name, explicit contract version, and domain-owned
input/output types. Plugin Manifest `provides` entries may reference only registered Typed Host Contracts; a
Plugin may provide several, but no provider exposes Plugin-private types across the Host boundary.
The common Plugin envelope standardizes identity, configuration, scope, lifecycle, criticality, and diagnostics;
business input/output remains contract-specific. A free-form `object` or untyped dictionary is not a valid
business output across the Host boundary. Informal「数据总线」means this contract surface plus Chassis-owned
artifact references and Host Events—not a second cross-Plugin message bus.
_Avoid_: Free-form capability string, Plugin interface, private provider API, shared Plugin event bus

**Plugin Manifest**:
The static metadata for one Plugin Package: canonical Plugin identity, version, provided Typed Host Contracts,
and its strict configuration Schema. It does not declare Plugin dependencies, permissions, process runtimes,
or hot-reload behavior.
_Avoid_: Runtime activation, dependency graph, security policy, package lock

**Host Contract**:
A stable platform-owned service or port available to every applicable Plugin, such as bounded transport,
secrets, logging, artifact access, or fact publication. It exposes no concrete Plugin implementation and does
not require one Plugin to activate another.
_Avoid_: Shared utility Plugin, service-locator entry, concrete Plugin API

**Host Event**:
An immutable, versioned message owned by the Benchmark Chassis and delivered through its Event Registry.
Plugins may observe or publish declared events, but an event cannot directly mutate Run, Trial, Session, or
fact state; state changes require a Chassis-owned typed command.
_Avoid_: Plugin callback, private cross-Plugin event, implicit state mutation

**Runtime Command/Event Flow**:
The one-way Chassis control rule in which a Plugin or Policy reads an immutable Runtime Snapshot and returns a
typed command, Runtime validates and applies that command, and only the successful state transition publishes
an immutable Host Event. Subscribers, metrics, fact ingestion, and reports consume events without mutating
Runtime state.
_Avoid_: Event-driven state mutation, subscriber callback control, Plugin-owned scheduler state

**Cross-process Runtime Protocol**:
Transport-neutral `RuntimeCommand` / `RuntimeEvent` messages between a Coordinator and an out-of-process
Runtime Adapter (START/HEALTH/EXECUTE/CANCEL/STOP and READY/…/EXITED). Distinct from Chassis
Runtime Command/Event Flow and from Host Events; Adapter wire events must not replace `EventEnvelope`
on the live load path (ADR 0086).
_Avoid_: Host Event substitute, SchedulingCommand, in-process RuntimeAdapter wire format

**Contract Slot**:
The Host-owned binding rule for one Host Contract, including provider cardinality and invocation semantics.
It refers to an activated Plugin only as a provider and never owns Plugin identity, configuration, version,
or lifecycle.
_Avoid_: Plugin category, Hook name, Plugin configuration section

**Contract Binding**:
The frozen edge from one Contract Slot to one Plugin Activation that declares the matching Host Contract.
An exclusive Slot requires exactly one provider, while a multi-provider Slot retains Plugin Set order; the
Host never chooses by name, version, installation order, fallback, or inferred preference.
_Avoid_: Plugin Activation, automatic provider selection, Plugin dependency

**Plugin Activation**:
One configured use of an installed Plugin under a single identity, version, configuration root, lifecycle,
and failure state. One activation may satisfy multiple Contract Slots without becoming multiple Plugins. Every
activation is explicit in the Benchmark Definition; Plugins cannot transitively activate Plugins, and the Host never
fills a missing Contract Slot with an implicit provider. The same installed Plugin may have multiple activations;
each has independent configuration, lifecycle, failure state, and activation identity.
_Avoid_: Slot binding, Plugin dependency, per-Contract Plugin instance

**Activation Name**:
The unique, stable, user-chosen name of one Plugin Activation within a Benchmark Definition. It distinguishes
multiple activations of the same installed Plugin and is the name used by references, diagnostics, and Run
provenance; the installed Plugin's own identity remains the separate `plugin` value.
_Avoid_: Activation ID, Plugin name, Contract role, runtime object name

**Plugin Scope**:
The single lifecycle boundary declared by a Plugin: `host` for a long-lived control-plane instance, `run` for
one frozen Run instance, or `execution` for one Result Processing or delivery attempt. A Run Plugin may create
private Trial Components, but Trial is not a Plugin scope or composition boundary.
_Avoid_: Trial Plugin, per-Slot lifecycle, mixed-scope Plugin

**Host Definition**:
The process-level declaration of `host` scoped Plugin Activations used by a long-lived Web or headless Host.
It is loaded and frozen at process start; a Benchmark Definition never repeats or overrides Host Activations.
_Avoid_: Benchmark Definition, Run Plugin Set, per-Run Host configuration

**Run Host**:
The common control-plane contract used by Web, TUI, and headless processes to validate definitions, resolve and freeze
Run dependencies, acquire resources, start or cancel Runs, and expose status. Adapters differ only in API/UI and
process-lifecycle concerns; they use the same Run Control and benchmark execution path and never own a second Trial
scheduler, Session state machine, or definition compiler.
_Avoid_: Web runtime, CLI scheduler, duplicated benchmark runner

**TUI Host**:
A Run Host adapter that presents an interactive terminal control plane for composing a Benchmark Definition, starting
and cancelling one Run at a time, scraping Observation Exposition for self-observation, showing unofficial in-trial
progress, and freezing Result Projection tables after each Trial. It is Chassis, not a Catalog Plugin and not a
reporter; extra panels, charts, table columns, and commands may be contributed through the UI Host contribution API
without becoming Benchmark Plugins. Formal TTFT/TPOT/Decode percentiles never appear on the live strip.
_Avoid_: TUI Plugin, reporter-as-TUI, Catalog-selected TUI, live authoritative percentile, second metric authority

**Plugin Criticality**:
The failure contract of one Plugin Activation. A `required` activation failing terminates its owning scope;
an `optional` activation fails as a whole and retains diagnostics, and cannot satisfy a required Contract Slot.
No Contract Binding has separate criticality, and no failed activation is replaced during its scope.
_Avoid_: Binding criticality, partial Plugin survival, runtime fallback provider

**Plugin Configuration**:
The single strict, versioned configuration root owned by one Plugin Activation and validated before any
preparation, network, or process start. It may contain explicit Host resource references but never another
Plugin's configuration or runtime service, and its normalized value is frozen once in Run provenance.
_Avoid_: Per-Slot config, copied manifest config, cross-Plugin config reference, compatibility migration

**Plugin Configuration Schema**:
The Plugin-owned strict typed schema that validates one Activation's config and supplies its defaults. The Host
does not duplicate Plugin-specific fields or defaults; normalized defaults are part of Activation identity and
Run provenance, while missing required values fail before execution.
_Avoid_: Chassis config union, central default table, implicit fallback

**Plugin Set**:
The explicit collection of Plugin Activations selected by one Benchmark Definition. It is a configuration
composition, not a Plugin, Bundle, dependency graph, or runtime service.
_Avoid_: Plugin profile, plugin dependency tree, active Plugin registry

**Bundle**:
An installable or distributable package composition that may contain multiple Plugins and configuration
templates. It is packaging input only; using a Bundle never implicitly activates a Plugin in a Run.
_Avoid_: Runtime Plugin Set, transitive activation, Profile

**Profile Package**:
An optional installable or distributable package that may publish additional Dataset Compatibility Profile
definitions for discovery. Built-in Profiles today live in the Chassis Profile catalog
(`datasets.preparation.profiles` and related modules); matching Dataset Plugin identities are registered from
that catalog. A Profile Package has no runtime identity or lifecycle of its own; a Run freezes one explicit
Dataset Plugin Activation (which binds one Profile by Plugin identity) and produces a Prepared Dataset Artifact.
Package presence never implicitly selects or activates a Profile.
_Avoid_: profile runtime, Prepared Dataset, Plugin Set, automatic activation,
requirement that each built-in Profile be a separate installable Plugin Package owning its Normalizer

**Policy**:
A typed decision rule used inside a Plugin or the fixed platform chassis. It may remain independently
testable and replaceable in code, but it is not independently installed, discovered, or bound by the Host.
_Avoid_: Policy Plugin, Hook Plugin, user-installed strategy

**Component**:
A private implementation part composed inside a Plugin or fixed platform Module. Its lifecycle and version
belong to its owner and it is never exposed as an independently selectable Host capability.
Its input/output types may be unified and fixed for internal composition, but the public stable input/output
boundary is the Typed Host Contract implemented by a Plugin; Runtime never binds a Component directly.
_Avoid_: Component Plugin, public Slot implementation, installable feature

**Workload Plugin**:
A Run-scoped Plugin that owns one complete user-selectable load mode as a single configuration root and failure
fate. Its factory compiles Activation config into a frozen `WorkloadCompilation` (or equivalent Host Contract).
Arrival, admission, ready-selection, think-time, context, retry, error, and warmup remain private to that mode:
they are not independently bindable Plugin Slots. Thickened modes (for example `fixed-concurrency`) own their
controller resolution under `plugins/workload/<id>/policies.py` and register into Chassis `CONTROLLERS`;
`LoadEngine` still interprets typed commands and runs the Trial. Remaining modes may still resolve inside
`engine/workload_resolution.py` until migrated.
_Avoid_: Workload Controller plus Policy Plugins, generic scheduling bundle, Trial Plugin

**Protocol Plugin**:
A Run-scoped Plugin that owns one complete wire API, including endpoint controls, authentication, headers,
timeouts, request encoding, response and stream decoding, error classification, and standard response-event
extraction. It emits Benchmark Chassis facts and cannot redefine their timing or terminal semantics.
_Avoid_: Protocol adapter plus Middleware Plugins, response Observer Plugin, provider bundle

**Output Chunk**:
One non-empty model-output fragment decoded from a Protocol response for one Attempt, such as text or a
structured tool-call fragment, with its observed offset. It is a response-observation unit rather than a
Session, Turn, Logical Request, or scheduling candidate; Runtime may use it to evaluate cancellation, while
metrics consume it as execution evidence.
_Avoid_: Chunk scheduler, Logical Request, Turn, server-side token control

**Transport Runtime**:
The Benchmark Chassis-owned implementation of bounded request dispatch, cancellation, connection limits,
process or network I/O, and cleanup. It is selected and versioned as execution environment provenance rather
than activated as a Runtime Plugin, so a Protocol Plugin never depends on a second concrete Plugin to execute.
_Avoid_: Runtime Adapter Plugin, scheduler Plugin, protocol companion Plugin

**Analyzer Plugin**:
An execution-scoped optional Catalog Plugin (`analyzer` → `AnalyzerDefinition`) that derives findings,
baselines, or bottleneck explanations from read-only Persisted Run Facts and Result Projections. It cannot
alter authoritative facts, metric definitions, or the projection it analyzes. Chassis `BaselineAnalyzer`
remains the baseline analysis Module; Catalog analyzers compose it. Thickened analyzers (for example
`bottleneck-analyzer`) own finding rules under `plugins/observation/<id>/` and emit typed `BottleneckAnalysis`
using Chassis finding types.
_Avoid_: Result Projection Plugin, report mutator, online metric authority, unbound analyzer object contract

**Exporter Plugin**:
An execution-scoped Plugin that converts a read-only Result Projection into one external artifact format.
It owns artifact layout and delivery-local diagnostics but never recomputes or rewrites benchmark facts.
Chassis `ReportQueryService` supplies typed projection queries; thickened exporters (for example
`csv-exporter`) keep render implementations under `plugins/delivery/<id>/` rather than in `results.reports`.
_Avoid_: Report Analyzer, Result Sink, mutable report model

**Result Sink Plugin**:
An execution-scoped Plugin that delivers an identified Result Projection to one external persistence or service
boundary. Delivery failure is isolated from the completed Run and Projection and is retryable as a new execution.
_Avoid_: Fact Store, exporter transport middleware, projection writer

**Authoritative Fact Store**:
The Benchmark Chassis-owned durable store for canonical Run Facts and terminal completeness. It is mandatory,
has one fixed semantic contract, and is not replaceable or selectable through Plugin Activation; external Result
Sink Plugins may consume committed projections without becoming fact owners.
_Avoid_: Result Sink, Plugin-provided database, report cache

**Result Store**:
The single local SQLite persistence boundary that contains Authoritative Run Facts and versioned Result
Projections. It is not a separate metrics database: typed Fact Queries and typed Projection Queries are its only
read contracts, while Console, reports, exporters, and sinks remain downstream consumers.
_Avoid_: metrics database, report-owned store, duplicated fact store

**Activation Reference**:
There is no direct configuration reference from one Plugin Activation to another. Cross-capability data moves
only through Chassis-owned Domain or Artifact Contracts at the declared lifecycle boundary, so an Activation
cannot create an implicit concrete Plugin dependency.
_Avoid_: Plugin dependency reference, activation injection, config pointer

**Dataset Plugin**:
A Run-scoped Plugin Activation that binds one Dataset Compatibility Profile by Plugin identity and compiles
`path`, optional Hub `split`, and Profile-owned settings into the Chassis `DatasetConfig` Host Contract before
any source I/O. Each source-backed Dataset Plugin identity adapts one dataset shape. The factory does not read
source bytes; Chassis Dataset Loading still orchestrates I/O and Prepared Dataset publication. Record Normalizer
ownership is migrating into per-shape plugin packages: thickened Profiles (for example `field-map` via
`plugins/dataset/field_map/`) export `ProfileDefinition` + Normalizer and self-register their Activation
descriptor; remaining built-ins may still be auto-registered from the Chassis Profile catalog via
`plugins/dataset/registry.py` until migrated. Physical Dataset Loading uses host-discovered Loader Plugins
auto-dispatched by locator (ADR-0087). Source-free generation uses a dedicated generated Dataset Plugin without
a Profile. IO format names are Loader Plugin identities, not Dataset Activation identities.
_Avoid_: user-selected `dataset.loader`, `jsonl-dataset` plus free `profile` string, Route Plugin,
acquisition-inside-Dataset-Plugin, Canonical-Artifact-from-factory

**Loader Plugin**:
A host-discovered physical-format or Hub-provider adapter (not a Benchmark Definition Activation). It claims
suffixes and/or URI schemes, decodes source bytes into raw row batches, and never selects or implements a
Dataset Compatibility Profile. Thickened loaders (for example `jsonl`) own format-specific decode under
`plugins/loader/<id>/`; Chassis `DatasetLoader` / `LoaderCatalog` retain discovery, fail-closed dispatch, and
shared loading infrastructure. The host freezes the catalog at startup and fails closed on zero or ambiguous
matches (ADR-0087).
_Avoid_: Activation-selected Loader, semantic Normalizer, Profile auto-detection

**Selection Plugin**:
A Run-scoped Plugin that applies one complete eligibility, ordering, quota, and randomness strategy to canonical
candidates under a Chassis-supplied Selection Demand and returns an ordered, provenanced Selection. The default
plugin owns deterministic policy application under `plugins/selection/default/strategy.py`; Chassis
`SelectionAssemblyService` validates demand, complete-sequence atomicity, Allocation, and artifact materialization
and never exposes internal Orderer or Selector Plugins as Slots.
_Avoid_: Orderer Plugin, Selector Plugin, quota Plugin, Trial allocator

**Telemetry Plugin**:
An optional Catalog Plugin (`telemetry` → `TelemetryDefinition`) that contributes extra sinks into the Chassis
`TelemetryCollector`. Client Health and Host Telemetry remain required Chassis-injected contracts; Target
Diagnostics may still be Chassis-configured without a Catalog Activation. A Telemetry Plugin must not redefine
authoritative benchmark facts, replace Client Health / Host Telemetry Chassis injects, or own the Observation
Exposition scrape surface.
_Avoid_: unbound telemetry catalog contract, Protocol diagnostics component, Trial Plugin, performance fact provider,
plugin-owned /metrics authority

**Client Health Contract**:
The Chassis-owned contract for optional process CPU and RSS ceilings that may participate in Trial
qualification. Tool self-bottleneck observations (event-loop lag, dispatch lag, result-queue pressure,
FD pressure, connector pressure, feed starvation) are Chassis Online Observation and Trial diagnostics,
not user-configured quality gates: saturation there means the benchmark tool itself is limiting the run.
The execution PluginGraph injects a required Chassis provider; it is not selected through Benchmark
Definition Activations. It does not become a performance metric source or mutate Runtime state.
_Avoid_: Host Telemetry Plugin, target counter, online metric authority, Catalog-selected Client Health Plugin,
configurable lag/queue/FD/connector/feed thresholds

**Target Diagnostics Contract**:
The contract for optional observations obtained from the measured inference service, such as bounded Prometheus
counter snapshots. Providers are Chassis-configured on the execution graph (cardinality 0..N), independent of
the Protocol Plugin, and supply diagnostics rather than replacement benchmark facts or metric formulas.
_Avoid_: Protocol response event, client health, server metric authority

**Host Telemetry Contract**:
The contract for host and accelerator resource samples, including CPU, memory, network, and GPU observations.
The execution PluginGraph injects a required Chassis provider today. Catalog `telemetry` activations may extend
collector sinks but do not Catalog-select or replace this required Host Telemetry provider. It shares the typed
sampling-window envelope with other observations but owns separate provenance, availability, and failure
semantics and cannot redefine benchmark metrics or Trial lifecycle state.
_Avoid_: Target diagnostics, client quality gate, GPU scheduler, Catalog-selected Host Telemetry as default

**Global Seed**:
The single top-level configuration value from which every stochastic Module derives an isolated random
stream. Non-random behaviour never reads it, and no nested workload, generation, admission, think-time,
or Selection configuration owns another seed.
_Avoid_: Module-local seed, shared mutable RNG, selection tie-break seed

**Logical Request**:
One workload demand derived from an independent item or one conversation turn, with one stable
identity and exactly one terminal outcome.
_Avoid_: Request attempt, HTTP request

**Attempt**:
One actual protocol execution of a Logical Request; a retry is a new Attempt for the same Logical
Request.
_Avoid_: Retry request, logical request

**Permit**:
A time-bound opportunity produced by an open-loop arrival process to admit one Logical Request.
_Avoid_: Request, token

**Rejected Request**:
A Logical Request terminated by admission before any Attempt starts.
_Avoid_: HTTP failure, unmet permit

**Deferred Request**:
A non-terminal Logical Request waiting for another admission opportunity.
_Avoid_: Rejected request, failed request

**Expired Request**:
A Deferred Request that reaches the Trial boundary without admission.
_Avoid_: Timeout attempt, rejected request

**Unmet Permit**:
A Permit that expires without admitting or rejecting a Logical Request.
_Avoid_: Rejected request, expired request

**Load Execution**:
The lifecycle stage that consumes a frozen workload plan, schedules Logical Requests, performs Attempts,
and persists raw execution facts as they occur. It succeeds only after all facts and terminal states are
durable, and excludes later metric derivation and reporting.
_Avoid_: Data preparation, post-run analysis, result reporting, 买菜, Dataset Loading

**Persisted Run Facts**:
The durable identities, events, timings, outcomes, diagnostics, and terminal completeness state produced
by Load Execution. They self-contain every non-payload fact needed by Result Processing without reopening
Prepared Dataset or Prepared Workload artifacts; prompt text, response bodies, media, and credentials are
excluded by default. Partial facts remain audit evidence but cannot support formal performance conclusions.
_Avoid_: In-memory summary, derived metrics, report model

**Result Processing**:
The lifecycle stage that consumes persisted execution facts to derive metrics, quality decisions,
aggregations, reports, exports, and remote projections without initiating Attempts or rewriting raw facts.
It may run between Trials to guide an adaptive Run and again after the Run for final aggregation.
_Avoid_: Raw fact capture, Load Execution, request handling, metrics database, 吃-as-SQLite-write

**Result Projection**:
A version-identified derivation of metrics, quality decisions, and Trial or Sweep aggregations from
Persisted Run Facts. Raw facts remain immutable; repeating projection is idempotent, while a formula
upgrade atomically replaces the Trial's current metric points so reports expose only one formula version.
_Avoid_: Raw facts, mutable metrics table, report artifact

**Projection Execution**:
One auditable attempt to produce an identified Result Projection from Persisted Run Facts under a frozen
projection contract. Failed attempts retain sanitized status and diagnostics without publishing a partial
projection; successful retries converge on the same deterministic Result Projection identity.
_Avoid_: Result Projection, Post-process Execution, mutable projection

**Online Observation**:
A transient, non-authoritative view of in-progress Load Execution used for progress display, health alerts,
and diagnostics. It cannot determine adaptive planning, formal quality, or report values, which require a
Result Projection over complete persisted facts. External live readers consume it through Observation
Exposition rather than inventing a second formal metric authority.
_Avoid_: Result Projection, capacity evidence, final metric, live authoritative percentile

**Unofficial Live Series**:
A transient, non-authoritative time series of in-trial arithmetic means for selected Metric Catalog sample
names (`ttft`, `tpot`, decode throughput) used only by TUI Host live charts. It is discarded when that Trial's
Load Execution ends and is never Persisted Run Facts, Result Projection, export, sync, or Run Provenance.
_Avoid_: live percentile, Observation Exposition series, metric_points, fact-store result, formal AM in reports

**Observation Exposition**:
The Chassis-owned, opt-in Prometheus/OpenMetrics scrape surface that publishes Load Engine process Online
Observation and related self-diagnostics for external readers such as a TUI or Grafana. It uses Gauge and
Counter series with low-cardinality labels, keeps run/trial identity on info-style metrics, and never becomes
Result Projection authority or a substitute for Target Diagnostics.
_Avoid_: plugin-owned /metrics, TUI-private live protocol, high-cardinality attempt labels, live formal TTFT/E2E

**Result Read Model**:
The read-side separation in which Online Observation serves transient progress and diagnostics, while the
versioned Result Projection serves all formal quality decisions, final Console output, reports, exports, and
remote delivery. A reader must not recompute formal metrics directly from raw request facts.
_Avoid_: shared mutable report state, online metric authority, exporter-owned formula

**Trial**:
One independently executed and evaluated workload experiment under one frozen set of test conditions,
containing its own optional warmup followed by measured execution. Each repetition is a distinct Trial
with its own complete Allocation, execution facts, validity, and Result Projection. It completes after all
allocated candidates reach terminal states, subject only to its Maximum Trial Duration.
_Avoid_: Sweep Point, warmup phase, request batch, repetition loop

**Maximum Trial Duration**:
The explicit upper time bound for one Trial, after which remaining allocated work cannot be newly admitted.
It is not a target measurement duration: a Trial completes normally earlier when every allocated candidate
has reached a terminal state.
_Avoid_: Required duration, allocation size, inter-Trial delay

**Sweep Point**:
One unique set of explicitly swept test conditions, such as concurrency and input/output token lengths,
while the Run's workload kind, target, protocol, duration, warmup contract, and other non-swept controls stay
fixed. Its repeated Trials provide independent evidence that is aggregated only after each Trial has completed
evaluation.
_Avoid_: Trial, concurrency value alone, aggregate Trial

**Fixed Trial Sequence**:
The deterministic Point-major order of Trials declared by a fixed Sweep: Sweep Points retain their declared list
order without value-based sorting, and each Point's Trials follow increasing repetition index.
_Avoid_: Concurrency-sorted order, repetition-major order, scheduler completion order

**Inter-Trial Delay**:
An explicit Run-level interval between one completed Trial Projection and the next Trial's warmup. It is
zero by default, is not part of either Trial's measured duration, and never acts as an implicit target reset.
_Avoid_: Trial warmup, hidden cooldown, measured idle time

**Repetition Allocation**:
The Sweep Point rule that assigns Prepared Workload candidates to repeated Trials with the same test
conditions. `reuse` assigns the same separate warmup and measured candidate sets, while the default `disjoint`
assigns non-overlapping warmup and measured sets to every repeated Trial. No mode permits any Warmup Candidate
to become a Measured Candidate within one Allocation Pool Pass; after a Pool cycle, a previously used Candidate
may receive another Trial or phase assignment.
_Avoid_: Selection copy, per-Trial self-allocation, dataset duplication

**Point Allocation**:
The rule that assigns Prepared Workload candidates among Trials belonging to different Sweep Points that
share one Selection. It is independent of Repetition Allocation because changing a test condition and
repeating one condition are different allocation relationships. Its default is `reuse`, so points compare
their conditions against the same warmup and measured candidate sets; `disjoint` is explicit when point-level
data independence is wanted. With Point `disjoint` and Repetition `reuse`, each Point owns a separate warmup and
measured reservation that all its repeated Trials reference. A changed input-token predicate creates another
Selection and Prepared Workload, while an output-token request control does not.
_Avoid_: Global repetition rule, Selection Policy, concurrency-only quota

**Allocation Block**:
A phase-separated Pool reservation from which one or more Trial Allocations take their required prefixes.
Point `reuse` combines Points in a Block sized for their largest phase demands while Point `disjoint` separates
them; Repetition `reuse` shares the applicable Block while Repetition `disjoint` creates one per repetition,
so making both axes `disjoint` gives every Trial its own Block.
_Avoid_: Per-Point reservation, shared Run allocation, Selection partition

**Allocation Pool Exhaustion Policy**:
The rule used when the remaining Prepared Workload cannot satisfy the next Trial's complete warmup and
measured Allocation. The default `cycle` begins another pass over the global Pool, including as many passes
as one complete Trial Allocation requires, while `fail` reports an exact static shortfall during preparation
or stops adaptive planning before creating an unallocatable Trial; a Trial never requests more candidates
after its Allocation is frozen. A non-empty Pool may satisfy a larger demand through `cycle`, while an empty
Pool is always terminal. A `cycle` shortfall produces one non-terminal Preparation Diagnostic containing the
Demand or adaptive Demand Envelope and actual Pool size rather than repeating a warning on every Pool Pass.
_Avoid_: Trial feed cycle, partial Trial allocation, silent early completion

**Allocation Pool Pass**:
One ordered traversal of the Prepared Workload Rank space by the global Trial allocator. `disjoint` prevents
overlap within a pass; Pool `cycle` closes the current pass and starts another from rank zero, where previously
used Candidates may receive new Trial or phase assignments, including within one Trial Allocation.
_Avoid_: Trial repetition, Feed iteration, Prepared Workload copy

**Session**:
One stateful execution of a prepared conversation within a Trial. It executes one or more Turns in
order and preserves conversation continuity between them; an independent request is not a Session.
_Avoid_: Conversation trace, Independent Request, Logical Request

**Active Session Window**:
The bounded set of Sessions currently admitted for scheduling in a Trial. Its maximum size includes both
Waiting Sessions and Running Sessions. Any successful or failed terminal Session releases its place; while the
Trial remains schedulable, the next not-yet-admitted Session from the Trial Session Supply fills that vacancy.
_Avoid_: Waiting-only pool, concurrent request limit, complete dataset population, active user pool

**Waiting Session**:
An admitted Session with at least one remaining Turn and no Turn currently in flight. A scheduler may select
the Session to run only its next Turn.
_Avoid_: Unadmitted Session, completed Session, queued Turn, waiting user

**Running Session**:
An admitted Session whose next Turn is currently in flight. A Session has at most one in-flight Turn, and the
number of Running Sessions is bounded separately from the Active Session Window.
_Avoid_: Active Session, Attempt, worker, running user

**Session Membership**:
The explicit canonical relation that assigns each request record to a Session and gives it a Turn order.
Session View accepts only Profile-produced membership and order; Workload Construction and Engine never infer
boundaries from User Keys, timestamps, adjacency, or source-specific heuristics.
_Avoid_: Conversation Partition Policy, implicit sessionization, idle-gap grouping, user fallback

**Authoritative Turn Order**:
The Dataset Profile-declared fact used to produce a Session's zero-based contiguous Turn ordinals. It may be an
explicit ordinal, a source conversation array position, or a source-specific ordering fact such as SWE `created`.
If two members cannot be unambiguously ordered by declared facts, the entire Session is rejected during
preparation; file name, Loader completion order, adjacency, and Request identity are not implicit tie-breakers.
_Avoid_: stable-sort accident, source ID tie-break, runtime ordering

**Canonical Request Record**:
A source-format-independent, self-contained request representation with one Request identity and optional
explicit Session membership and Turn order. It preserves enough information to construct either an
Independent Request or an ordered Session without consulting the source format or the Trial scheduler.
_Avoid_: Workload Unit, Session Candidate, source row, Trial input

**Execution Sequence**:
The unified prepared and runtime unit containing one or more ordered Turns. An independent Request is a
single-Turn Execution Sequence; a multi-turn Session is an Execution Sequence with explicit Session
Membership and ordered Turns. Sequence scheduling never changes Turn order.
_Avoid_: Independent-vs-Session scheduler branch, request artifact, conversation artifact

**Workload View**:
The fixed downstream projection of one Canonical Dataset as either `request` candidates, one per Canonical
Request Record for single-request sources or one final-turn projection per source conversation, or `session`
candidates grouped by explicit Session Membership and Turn order. For a multi-turn source conversation, its
request projection uses the final user Turn's complete context prefix and does not emit intermediate Turns as
additional independent Requests. These two views are stable Engine input kinds rather than a general Plugin
Slot; source-specific variation belongs to Dataset Compatibility Profiles, and runtime variation belongs to the
Workload mode's private Policies as compiled by the Workload Plugin and interpreted under Chassis LoadEngine
scheduling.
_Avoid_: Dataset format, Trial kind, Conversation Partition heuristic, Scheduling Plugin, View Plugin

**Conversation Request Projection**:
The Request View representation of a source conversation: exactly one independent Request built from the
conversation's final user Turn and its complete preceding context. It measures one model response for the full
conversation prefix; intermediate conversation Turns remain available only through Session View.
_Avoid_: one Request per conversation row without context, one Request per source Turn, replayed assistant answer

**Request Projection Relation**:
The Dataset Profile-produced relation that declares which Canonical Request Record represents each Request View
candidate. A single-turn source maps one record to itself; a conversation-shaped source maps one conversation to
its final-context record. Workload View executes this relation but never infers it from Session Membership,
timestamps, adjacency, or source order.
_Avoid_: final-turn heuristic, session-key fallback, representative-row guess

**Request Projection Identity**:
The stable identity of a candidate in Request View, produced by the Dataset Profile's Request Projection
Relation. It is distinct from the representative Canonical Request Record's `source_request_id`; the relation
also preserves that representative ID and any source conversation lineage so prepared, allocated, and runtime
facts can explain which source Turn the independent Request represents.
_Avoid_: source request ID reused as candidate identity, Session identity, Logical Request identity

**Preparation Count Ledger**:
The structured preparation facts that explain population changes before Load Execution. It records source rows,
canonical records accepted and rejected by Profile, rejection counts by reason, Request Projection candidates,
Session Population size, Selection eligibility and selected candidates, and each Trial's frozen Session Supply.
Every reduction or expansion is attributed to its owning preparation stage and is emitted both in preparation
diagnostics and in the user-facing preparation log; a warning without counts is insufficient.
_Avoid_: runtime metric, approximate candidate count, silent filtering, log-only count

**Sequence Selection Atomicity**:
The rule that Selection accepts or rejects one complete Execution Sequence as a unit. Request View evaluates one
Request Projection candidate; Session View evaluates the entire ordered Session, including every required Turn.
Selection never removes an interior Turn, compresses ordinals, or creates a shorter replacement Session. A failed
Sequence is excluded with a reason in the Preparation Count Ledger.
_Avoid_: per-Turn filtering, ordinal compaction, partial Session, runtime skip policy

**Sequence Demand Accounting**:
The count contract for preparation and execution. Selection, `measured_candidates_count`, Trial Allocation, and
Trial Session Supply count complete Execution Sequences; Active Session Capacity counts admitted Session
Sequences; in-flight limits count concurrent Turns; and request-rate consumes one Permit for each dispatched
Turn's Logical Request. Request View happens to have one Turn per Sequence, but its identities and facts remain
distinct from Session View's multi-Turn accounting.
_Avoid_: candidate count as Turn count, active capacity as in-flight count, request-rate as Session admission rate

**Recorded Snapshot Replay**:
The Session execution mode in which each Turn carries a complete recorded request snapshot, including its own
messages, tools, tool choice, and request controls. The Engine dispatches snapshots in declared order and records
the actual response, but never uses that response to rebuild a later snapshot. Tools are Turn-scoped and may
change between Turns. This mode replays a recorded Agent trace; it does not claim live tool execution or dynamic
Agent continuation.
_Avoid_: append-actual-output replay, live Agent continuation, Session-level tool registry

**Live Text Continuation**:
The Session execution mode for pure text user/assistant conversations in which each prepared Turn carries only
its newly introduced user input. After a successful Turn, the actual assistant text becomes history for the next
Turn; recorded assistant answers are reference data and are not replayed into that context. Structured tool calls,
tool results, or dynamic system injection make this mode ineligible during preparation.
_Avoid_: recorded snapshot, cumulative Turn input, live tool Agent

**Session Population**:
The complete count and ordered set of Sessions produced by the `session` Workload View from one Canonical
Dataset. It is a dataset fact, is computed before Trial execution, and is not the same as a Trial Allocation
or the current Active Session Window.
_Avoid_: User count, active sessions, measured candidates, selection pool

**Source Session Population**:
The Session count produced directly by Profile Session Membership before executable capability filtering. It
describes source-format population even when some Sessions later fail completeness, protocol, media, or target
compatibility checks.
_Avoid_: executable population, Trial Session Supply, active window

**Executable Session Population**:
The Session count remaining after complete Sequence validation and selected Protocol/media capability checks,
before Selection predicates and Trial Allocation. Only these Sessions can enter Selection for Session View.
_Avoid_: source population, selected candidates, active window

**Trial Session Supply**:
The frozen set of Sessions that one Trial may consume after Selection and Trial Allocation. Initial admission
and every replacement into the Active Session Window draw only from this set; Load Execution never expands it
by reading unallocated Sessions from the complete Session Population.
_Avoid_: Session Population, active sessions, runtime dataset pool, replenishment dataset

**Active Session Capacity**:
The configured maximum number of Sessions admitted into one Trial's Active Session Window. The actual active
count may fall below this capacity when the Trial Session Supply is exhausted; capacity is not a guarantee
that the scheduler can replenish completed Sessions.
_Avoid_: Fixed active count, maximum in-flight Turns, Session Population

**Trial Session Supply Exhaustion Policy**:
The Trial rule applied when every Session in the Trial Session Supply has been admitted and no new Session can
fill a completed Session's vacancy. `stop` prevents new Turn scheduling and drains already sent requests;
`continue` lets all already active Sessions finish their remaining Turns. The policy does not decide whether a
Trial starts when Active Session Capacity exceeds either the complete Session Population or its Trial Session
Supply; those conditions are distinct preparation warnings.
_Avoid_: Pool cycle, cancellation policy, shortfall failure

**Ready Session Selection**:
The policy that chooses one eligible Waiting Session when the scheduler is ready to dispatch another Turn.
`round-robin` and `random` change only which Session is chosen; the chosen Session always emits its next Turn
in order, and selection never creates, retires, or reorders Session membership.
_Avoid_: User sampling, Turn sampling, Session partitioning, admission pacing

**Session Reselection Probability**:
The probability applied after a Session successfully completes a non-final Turn to decide whether it relinquishes
its current-turn continuity preference before the next ready dispatch. `0.0` preserves the current Session's
continuous preference, `1.0` always returns the choice to Ready Session Selection, and intermediate values mix the
two using the Global Seed. The draw occurs only when the next Turn's think time has elapsed and the Session
re-enters the ready set; a Session never consumes a draw while thinking. It does not control Session admission,
request-rate, or dataset sampling.
_Avoid_: session sample rate, Session admission rate, Turn probability, dataset row sampling

**Preferred Ready Session**:
A Waiting Session whose next Turn retains one dispatch-scoped continuity preference after think time. Preferred
Ready Sessions are selected before Normal Ready Sessions, while ties within either class still use Ready Session
Selection. A Logical Request retry also returns the same Logical Request to this class without a reselection draw and with a
new Attempt identity. Dispatch consumes the preference; it never bypasses Permit, request-rate, or in-flight limits.
_Avoid_: pinned Session, exclusive Session, priority queue weight, active Session

**Normal Ready Session**:
A Waiting Session without a continuity preference. It remains eligible for the configured Ready Session Selection
whenever no Preferred Ready Session is eligible. A newly admitted Session's first Turn always enters this class;
continuity preference can arise only after a prior successful non-final Turn and completed think time. A
`skip-turn` transition with a remaining Turn enters this class after its think time without a reselection draw;
the skipped Logical Request does not contribute an assistant message to live context.
_Avoid_: inactive Session, unadmitted Session, low-priority Session

**Terminal Session Cleanup**:
The invariant that a terminal Session retains no Preferred Ready, Normal Ready, think-timer, or retry-timer
reference. `end-session` releases its Active Session place and permits replacement while the Trial remains
schedulable; `abort-trial` clears all undispatched ready/timer state, prevents replacement, and only drains
already sent requests.
_Avoid_: deferred replacement, terminal ready entry, drain-time activation

**Session Dispatch Pacing**:
The optional timing or probability rule that controls when a ready Session may be selected after a scheduling
opportunity. It is separate from Ready Session Selection: a uniform or exponential distribution describes
pacing, while round-robin or random describes identity choice.
_Avoid_: Sampling distribution for dataset rows, Turn order, think-time policy

**Post-process Execution**:
One actual report, export, or remote-sync invocation against an identified Result Projection. Its failure
and retry lifecycle is independent of the completed Run and projection and never rewrites either.
_Avoid_: Run status, Result Projection, current export state

**Eligible Unit**:
A prepared workload unit that remains available after the configured selection rules have been
applied for a Trial's data requirements.
_Avoid_: Selected request, measured request

**Warmup Unit**:
An Eligible Unit assigned to one Trial's warmup and excluded from measured execution within the same Allocation
Pool Pass. A later Pool pass may assign the same Candidate to measured execution.
_Avoid_: Measured Unit, cached first Turn

**Measured Unit**:
An Eligible Unit assigned to a Trial's measured execution and excluded from warmup within the same Allocation
Pool Pass. A later Pool pass may assign the same Candidate to warmup.
_Avoid_: Warmup Unit, successful request

## Data Resources

**Resource Locator**:
A dataset or tokenizer reference interpreted as an explicit local path, an existing relative path, or
an otherwise unresolved `namespace/name` Hub identity, in that order. A Hub locator may use an optional
provider prefix (`hf://`, `huggingface://`, `modelscope://`) and an optional `@revision` pin; omitting
the pin uses the provider default.
_Avoid_: File path, Hub ID, source kind

**Bundled Resource**:
An audited tokenizer or corpus asset shipped with the benchmark distribution so a supported workload can
start without contacting an external service.
_Avoid_: Download cache, user dataset

**Runtime Artifact Cache**:
A Provider-SDK-managed local cache of an external dataset or tokenizer snapshot acquired during
preparation. It is disposable preparation input identified by the resolved Provider revision; an
already Prepared Dataset does not depend on it during a Trial.
_Avoid_: Bundled resource, prepared dataset

**Resource Acquisition Policy**:
The versioned rule that resolves a dataset or tokenizer from an existing local resource first, then
HuggingFace, then ModelScope. The first provider yielding a valid artifact wins without cross-provider
content equivalence, and the policy is fixed inside Dataset Loading rather than exposed as a Slot.
_Avoid_: Hub priority configuration, automatic region detection, mirror guess

**Resource Resolution Chain**:
The internal Dataset Loading mechanism made from ordered Local, Hub, and, for tokenizers, Bundled adapters that
delegates a miss or unavailable automatic source to the next adapter. An invalid explicitly local
resource or a matched resource with failed integrity is terminal.
_Avoid_: Provider slot list, Hub plugin sequence

**Resolved Resource Revision**:
The immutable provider commit that identifies one acquired dataset or tokenizer snapshot when such
evidence is available. A locator that omits `@revision` uses the provider default and may resolve to a
newer revision on a later preparation; provenance then may omit `resolved_revision`.
_Avoid_: Requested revision, cached latest version

**Dataset Artifact**:
The native local file or file tree selected from a local or Hub dataset source, together with its
resource identity and selected Dataset Variant. Acquisition does not re-encode its physical format.
_Avoid_: Prepared Dataset, normalized JSONL copy, Provider cache directory

**Dataset Format**:
The physical encoding of a local Dataset Artifact, inferred by default and explicitly overridable only
for local resources. A directory is a file layout rather than a format.
_Avoid_: Dataset source, directory format, Hub Provider

**Dataset File Schema Compatibility**:
The rule for combining files in one Dataset Selection Scope by field name: missing fields become null,
and equal fields accept only lossless common-type promotion. A type conflict with no lossless common
representation terminates preparation rather than stringifying values or trusting the first file.
_Avoid_: Canonical workload schema, first-file schema, best-effort coercion

**Dataset Loading**:
The Chassis Module that accepts a Resource Locator, discovers installed Loader Plugins, auto-dispatches
exactly one Plugin from local suffix or Hub scheme evidence, and returns bounded Arrow `ProfileInputBatch`
rows plus provenance. Users never configure a Loader Activation. A recognized resource that fails
acquisition, integrity, or loading is terminal (ADR-0087).
_Avoid_: user-selected `dataset.loader`, Loader-as-Profile, Dataset semantics inside a Loader, Load Execution

**Dataset Loading Concurrency**:
The bounded internal parallelism used when a Dataset Selection Scope contains multiple independently
readable files. It is automatically derived from available CPU, file count, batch size, and memory
budget and recorded in preparation diagnostics; a single ordinary JSON file remains single-stream.
_Avoid_: Dataset worker configuration, unbounded file fan-out, runtime tuning slot

**Record Normalizer**:
The sole dataset-semantics capability that maps loaded Arrow RecordBatches to zero or more records in
the single canonical Arrow workload schema declared for a Prepared Dataset. It owns semantic expansion
and emits a Normalization Rejection for every intentional filter without introducing a separate row
object model or wrapping Dataset Loading; no raw source representation crosses its output seam.
_Avoid_: Dataset adapter, row normalizer, physical reader, Hub adapter, protocol adapter

**Canonical Workload Record**:
The source-format-independent record emitted by a Record Normalizer, containing canonical model input,
identity, partition keys, historical facts, and declared request controls needed by later preparation.
Downstream stages consume it without reopening, embedding, or reinterpreting the raw source record.
_Avoid_: Raw record wrapper, protocol request, normalized source JSON

**Workload Candidate**:
The Selection-addressable description of one possible runtime workload unit derived from one or more
Canonical Workload Records. It fixes one Execution Sequence identity, ordered record membership, and selection
facts without materializing the complete request-ready workload. Reusing a candidate through `cycle` creates
a new Execution Sequence runtime identity while preserving the Candidate identity; it never reuses a prior
Attempt or continues a completed Sequence.
_Avoid_: Canonical Workload Record, Prepared Workload, Logical Request

**Workload Construction**:
The frozen preparation capability that indexes Canonical Workload Records as Execution Sequence candidates and
materializes and atomically publishes selected candidates as one unified Prepared Workload, including every
allocation-independent token, context, media, and target-compatibility fact. A one-Turn and a multi-Turn
candidate use the same resource shape; one adapter owns indexing and publication so the operations cannot disagree.
_Avoid_: Workload Builder, independent-request builder, Session builder, separate Indexer Plugin, separate
Materializer Plugin

**Dataset Preparation Route**:
The frozen internal orchestration derived from Dataset configuration that orders fixed Modules and the
Profile Slot needed to produce Canonical Workload Records. A Route owns topology, and one concrete Profile
Plugin fills that semantic seam when source data requires normalization; a Route is neither a Slot, a Plugin,
nor a public configuration choice. All Routes join the same workload-construction pipeline after canonical
records exist, while diagnostics and provenance may expose the resolved Route identity.
_Avoid_: `dataset.route`, Route Plugin, pipeline Slot, configurable stage list, mandatory reader-normalizer-builder triple

**Generation Mode**:
An explicitly selected `dataset.generation.kind` that chooses a Dataset Preparation Route and owns the
requirements and meaning of its dataset path, tokenizer, canonical input kind, and generation parameters.
A mode may generate without a Dataset Source or may load and normalize source data before the shared
Random Generator; without a Generation Mode, a usable Dataset Source is required. Its canonical input
kind is explicit and independent of the later target Protocol, and each mode validates one strict typed
settings contract rather than accepting open-ended generation mappings.
The only modes are `tokenizer-random`, `text-token-random`, and `empirical-random`.
_Avoid_: Path-inferred generation, Dataset Loading fallback, implicit synthetic mode, generation kind alias

**Source-free Generation**:
The explicit input mode selected by a source-free `dataset.generation.kind`, never merely by omitting
`dataset.path`. Chassis-owned generation uses the selected mode's parameters and tokenizer facts to
produce Canonical Workload Records; Dataset Loading is absent, and no Dataset Compatibility
Profile or Record Normalizer participates. Generation is a built-in Module rather than a discoverable
Plugin, so there is no Generator Slot. An explicit empty path is invalid, and omitting both a usable
Dataset Source and a Generation mode is a configuration error.
_Avoid_: Default generation, empty dataset, empty-path sentinel, tokenizer generation Plugin, generated raw rows

**Canonical Text Source**:
The ordered text extracted only from canonical model input for Text-token Generation. It preserves
record, message, and Content Part order while excluding identities, timestamps, usage, Historical
Responses, tools, structured metadata, and media; an input with no usable text tokens is invalid.
_Avoid_: Raw scalar scan, whole-row text, protocol-serialized request, historical response corpus

**Empirical Workload Model**:
A bounded, versioned model derived only from Canonical Workload Records, any required resolved
Conversation Partition, and an identified tokenizer for empirical generation. It retains correlated
workload structure, semantic-segment lengths, token features, and tool-use patterns without merging
Historical Usage with tokenizer-derived facts or encoding a target Protocol. Input segments and token
features use the current tokenizer, while generative output-limit modeling uses Historical Completion
Tokens only.
_Avoid_: Input/output histogram, raw dataset profile, independent marginal distributions, protocol trace template

**Generation Concurrency**:
The bounded multi-process execution that materializes stable ordinal batches and merges them in ordinal
order. Each independent request or whole session derives its random stream from the global seed and unit
ordinal, while worker count is limited by CPU and Dataset memory budget and cannot change generated content.
_Avoid_: Shared random generator, worker-index seed, parallel conversation turns, unbounded generation queue

**Tool Definition**:
The lossless canonical carrier for a source tool definition, preserving order and extensible fields
without asserting a Provider's wire-level validity. Record Normalizers preserve it and Protocols validate
and encode it for a target API.
_Avoid_: OpenAI tool JSON validation, raw dataset row, request body tool

**Tool Call**:
The lossless canonical carrier for a source tool invocation or result, preserving order, call identity,
arguments, and extensible fields without binding later stages to provider wire keys. Protocols validate
whether it can be sent to a target API.
_Avoid_: `tool_calls` JSON validation, `tool_call_id` field, provider delta

**End-to-End Multimodal Dataset Support**:
The preservation of image, audio, or video content from dataset loading through normalization,
preparation, and a compatible protocol request sent to the target model.
_Avoid_: Decodable media column, load-only multimodal support

**Media Locator**:
An immutable canonical description of where source image, audio, or video content may be acquired,
including its kind, source location, and any declared media type, identity, or size. It does not prove
that the content is accessible, safe, or compatible with the selected target Protocol.
_Avoid_: Media Reference, downloaded media, provider payload

**Media Reference**:
An immutable reference from a Prepared Workload to verified local media in its Prepared Media Store,
including kind, local location, media type, content identity, and size. It never embeds binary content
or base64 and is the only media form accepted by a target Protocol.
_Avoid_: Media Locator, media payload, inline blob, temporary SDK object

**Prepared Media Store**:
The immutable local media owned by one Prepared Workload and published, leased, or evicted atomically
with it. Completed Run facts retain media identity and provenance rather than guaranteeing the bytes.
_Avoid_: Provider download cache, independent media cache, permanent result attachment

**Content Part**:
One protocol-independent, ordered component of model input: text or a Media Locator in a Canonical
Workload Record, and text or a Media Reference after Workload Materialization. Protocols alone map
prepared Content Parts to provider-specific wire encodings.
_Avoid_: OpenAI content item, inline base64, protocol payload fragment

**Media Capability**:
The declared media kinds, placements, cardinalities, and mixed-kind combinations a Record Normalizer
may produce or a target Protocol may accept. Canonical input preserves every Content Part in source
order, and Workload Materialization rejects any selected combination outside the Protocol's capability;
Protocol wire encoding may package media bytes but never transcodes their content.
_Avoid_: Runtime media guessing, best-effort media conversion

**Media Bounds**:
The hard per-item, aggregate, and decoded-structure limits applied while localizing selected media during
Workload Materialization. Effective limits are the stricter of Dataset safety and Protocol limits, while
the aggregate managed-media limit belongs to the Prepared Workload; exceeding any bound fails Workload
Preparation rather than deferring failure to Load Execution.
_Avoid_: Media warning threshold, runtime payload limit

**Tokenizer Match**:
An association between a target model identity and one exact tokenizer snapshot, including the evidence
that proves compatibility. Automatic resolution accepts only verified evidence; other matches require
an explicit tokenizer Resource Locator.
_Avoid_: Similar tokenizer, fallback tokenizer

**Tokenizer Requirement**:
The frozen preparation plan's declaration of whether exact tokenization is needed for the candidate
universe or only the selected workload. A tokenizer is absent by default and becomes mandatory only when
a selected capability cannot operate from existing facts; it is an identified resource dependency rather
than a Plugin Slot.
_Avoid_: Global tokenizer requirement, always-on token counting, Tokenizer Plugin, Provider Slot

**Dataset Compatibility Profile**:
The reusable compatibility definition for any source schema satisfying its contract, selected by activating the
matching Dataset Plugin. A Profile declares settings, Normalizer factory, and conversational vs independent
semantics. Thickened Profiles live in their Dataset Plugin package and are included in the Chassis Profile
catalog; remaining built-ins may still be Chassis-owned `ProfileDefinition` entries until migrated. Activating
the matching Dataset Plugin binds that Profile by identity; Chassis runs normalization during Dataset
Load/Normalization using the Profile's factory.
_Avoid_: Automatic Profile detection, user-configured `profile` string beside a format Plugin, Dataset Preset,
Loader-as-Profile

**Historical Token Usage**:
The source-observed prompt and completion token counts from an earlier execution, retained as immutable
Prepared Dataset facts. They describe what occurred and never double as a requested output limit.
_Avoid_: Expected token count, max output tokens, tokenizer estimate

**Prepared Input Token Count**:
The token count computed for canonical model input with one identified current tokenizer during Workload
Preparation. It is derived for the complete candidate universe only when Selection depends on it and
otherwise for selected candidates only; it never becomes tokenizer-independent Prepared Dataset identity.
_Avoid_: Historical prompt tokens, provider usage, tokenizer-independent length

**Selection Input Token Count**:
The input-token value used by an input-token Selection Policy. A source record's Historical Prompt Tokens
are used when present; otherwise the current resolved tokenizer computes the value. Each value carries its
origin so mixed source-usage and tokenizer-derived values are never presented as one uniform tokenizer fact.
When a missing value cannot be computed for any record, Workload Preparation terminates rather than
excluding that record or recording a Normalization Rejection.
_Avoid_: Prepared Input Token Count, silent usage fallback, raw token field

**Candidate Token Index**:
An optional immutable mapping from every Workload Candidate identity to its Selection Input Token Count,
created only for an independent-request workload when Selection depends on exact token facts. Conversation
candidates cannot use the single-value input-token bounds because reducing multiple Turn token counts to one
value would introduce undeclared Session semantics. The index identity combines the Prepared Dataset,
token-count source policy, any tokenizer identity used for missing values, and the token-count contract
version, and it never modifies Prepared Dataset records or candidate facts.
_Avoid_: Historical usage index, Prepared Dataset column, generic enrichment framework

**Historical Response**:
The optional model output observed for a source request before preparation. It is retained independently
from model input and is never resent unless an explicit context or evaluation policy consumes it.
_Avoid_: Assistant input message, current Attempt response, opaque metadata

**Requested Output Limit**:
The maximum output tokens requested for a future Attempt, derived from an explicit source request limit
or workload override independently of Historical Token Usage. A generative Random Generator may sample
it from its declared distribution, while non-generative input kinds do not carry one. It is applied while
constructing the future request and never acts as a Candidate Selection predicate. An explicit Trial
override replaces the Prepared Request Template's value for every independent request or Conversation Turn;
without an override, each template value is retained, and a Retry keeps the same effective limit.
_Avoid_: Historical completion tokens, expected output tokens

**Replay Output Policy**:
The explicit rule that may derive a future Attempt's Requested Output Limit from source request controls,
Historical Token Usage, or a workload override. A Profile never activates this policy implicitly.
_Avoid_: Completion-token fallback, normalizer output limit, hidden max tokens

**Normalization Rejection**:
The persisted fact that one identified source record was intentionally excluded by a Dataset
Compatibility Profile for a stable reason. It contains source and Profile identity but no source payload;
an unexpected parsing, schema, or execution failure is not a Normalization Rejection.
_Avoid_: Normalization error, skipped bad row, sampled issue

**Dataset Variant**:
The selected subset and split within a Hub dataset. A unique value may be inferred, while multiple
available values require an explicit selection.
_Avoid_: Dataset format, Dataset Compatibility Profile

**Dataset Selection Scope**:
The declared completeness boundary of a dataset input: one explicit file, the files present in an
unmanaged local directory, or the complete Provider-declared files of a Hub variant or managed snapshot.
An unmanaged directory recursively selects its single detected Dataset Format; multiple detected
formats require an explicit format that selects only matching files rather than merging formats.
_Avoid_: Sampling selection, inferred missing shards

**Dataset Source Order**:
The deterministic order key of selected dataset records, using relative path and in-file row position
by default. A Dataset Compatibility Profile may replace the file portion with a parsed filename
timestamp and relative-path tie-breaker; loading may materialize records in parallel completion order,
while Selection Order derives rank from the stable key unless a Selection Policy declares another
canonical ordering.
_Avoid_: Filesystem enumeration order, worker completion order, guessed timestamp order, Orderer Plugin

**Selection Order**:
The deterministic rank defined by a Selection Policy for eligible Prepared Dataset candidates. Its
default uses chronological order when every candidate has a Historical Start, otherwise Dataset Source
Order when none has one. A population mixing present and absent Historical Starts is invalid rather than
being partially reordered. The logical meaning is independent of whether execution uses streaming, top-K,
external sort, or a fused query.
_Avoid_: Ingestion order, worker completion order, physical sort artifact

**Selection Policy**:
The complete declared rule for candidate eligibility and order, including predicates, ordering, quotas,
deterministic seeds, and any explicit candidate-pool cap. It does not repeat the number of candidates
required by Trials; one Selection module may fuse or push down its clauses without changing their semantics.
It may reference only closed canonical candidate facts and never raw source fields, source-schema paths, or
arbitrary metadata dimensions. It is one public policy, not separately configured Orderer and Selector
Plugins; internal predicate, ranking, and quota steps remain implementation details. It has one fixed typed
structure with optional input-token bounds and an optional User Key quota; it is not an ordered list of
selectors or an arbitrary composition DSL. When both constraints are present, input-token bounds determine
eligibility first, the default Selection Order establishes priority, the User Key quota retains each user's
highest-priority candidates, and Selection Demand then limits the total. A shortfall is terminal under Pool
`fail`; under Pool `cycle`, every surviving Candidate forms the finite Pool and only zero survivors is terminal.
When neither constraint is present, the policy is `all`; a User Key quota never round-robins users or
introduces randomness. Input-token bounds are an explicit inclusive minimum and maximum; equal endpoints
mean an exact match, and Selection never invents a tolerance or bucket. They apply only to independent-request
candidates; a conversation workload requires a separate explicitly defined Session policy rather than an
implicit Turn aggregation.
_Avoid_: Orderer Plugin, Selector Plugin, filter-only pipeline, raw-field selector, selector-orderer chain

**Selection Demand**:
The exact or bounded number of candidates required for one Run, derived from Trial descriptions, warmup,
measured counts, concurrency multipliers, Point Allocation, and Repetition Allocation. It is computed rather
than configured as a duplicate Selection Policy limit. Selection never returns more than this Demand; Pool
`cycle` may accept fewer surviving Candidates but never expands materialization beyond it. Every count is in
whole Workload Candidates: one independent request or one complete conversation Session, never individual
Turns from a Session.
_Avoid_: Selector limit, candidate-pool cap, measured count alone

**Adaptive Search Demand Envelope**:
The preparation-time upper bound on unique candidates an adaptive SLO search may consume from one immutable
Prepared Workload. Point reuse requires the largest possible Point demand; Point disjointness requires the
largest valid path for the selected Adaptive Search Method. A binary path contains its seed prefix and one
bracket's worst midpoint refinement, while an interpolated path contains its seed prefix and one bracket's
largest result-driven refinement sequence only until the remaining bracket reaches the configured concurrency
tolerance. It never assumes tolerance one or reserves the whole integer domain. Every search-generated Point
contributes the Run's full configured repetitions rather than one special search Trial.
_Avoid_: Whole-domain reservation, largest-two estimate, runtime artifact growth

**Adaptive Search Method**:
The rule that chooses the next numeric concurrency Point inside an established passing/failing bracket. The
default `interpolated` method estimates the boundary from projected SLO metrics and falls back to a midpoint,
while explicit `binary` always refines by midpoint; both stop at the declared concurrency tolerance.
_Avoid_: Allocation Policy, default binary search, unbounded optimizer

**SLO Seed Prefix**:
The consecutive leading subset of explicitly configured adaptive concurrency Points actually evaluated in
their declared order until the search forms its first passing/failing bracket or terminates without one.
_Avoid_: Entire integer domain, largest two concurrencies, all configured seeds unconditionally

**Adaptive Sweep Point**:
A Sweep Point generated by the SLO search after evaluating earlier Result Projections. It inherits the Run's
complete Trial contract and repetition count, and the search advances only after all of its Trial Projections
have been aggregated.
_Avoid_: Search probe request, single-Trial Point, provisional concurrency

**Sweep Termination**:
The ordered rule that ends a fixed or adaptive Sweep. Without SLO or an optional stop criterion, every declared
Point runs; adaptive search stops after a tolerance-bounded bracket refinement or after exhausting seeds without
a bracket, while a stop criterion may end seed expansion only before a bracket exists. Hard failures always take
precedence, and a formed bracket always takes precedence over the optional stop criterion.
_Avoid_: Scheduler cancellation, quality qualification, arbitrary early exit

**Sweep Stop Criterion**:
An optional metric threshold that ends adaptive seed expansion before a pass/fail bracket exists, or ends a
fixed Sweep at the first triggering Point. It is a termination control rather than a replacement for SLO
capacity qualification; once adaptive search has a bracket, the search completes before this criterion is used.
Omitted or empty stop criteria mean the stop rule is inactive.
_Avoid_: Goodput Criterion, client-health hard failure, adaptive SLO

**Goodput Criterion**:
A per-request sample comparison that decides whether a succeeded request counts toward goodput metrics.
It uses Metric Catalog latency/throughput sample names without a distribution statistic
(`ttft`, `e2e`, `tpot`, `decode_throughput`). It does not fail the Run by itself.
_Avoid_: Trial aggregate SLO, Sweep Stop Criterion

**Metric Catalog**:
The authoritative registry of reportable metric names, allowed statistics, units, workload applicability, and
availability rules used by Result Projection, SLO criteria, and Sweep Stop Criteria. Configuration validation
consults it before preparation and lists the valid metric/statistic pairs when a reference is unknown. The
canonical distribution metrics include `ttft`, `tpot`, `itl`, `e2e`, input/output tokens, Prefill/Decode
throughput, and Session distributions. Their common statistics are `n`, `eligible_n`, `am`, `std`, `tm`,
`p1`, `p5`, `p10`, `p50`, `p90`, `p95`, `p99`, `min`, and `max`; Prefill/Decode throughput add `hm` and
`twm`, while TPOT adds `twm` only. Load, lifecycle, cache, goodput, and concurrency metrics use `value`.
These formula-v6 names are the only Trial statistic contract. Configuration may write the composite form
`{metric}_{statistic}` (for example `ttft_p90`) and may spell arithmetic mean as `mean`/`avg`, which
normalize to catalog `am`; `e2el`, `median`, and `trimmed_mean_10pct` remain invalid.
_Avoid_: Metric string table, report-only enum, ad hoc criterion parser

**Metric Criterion**:
A typed comparison of one Metric Catalog name and one allowed statistic against a normalized threshold.
Configuration accepts either separate `metric` + `statistic` fields or one composite `metric` token such as
`ttft_p90` / `ttft_mean` / `workload_rps`. Time thresholds use duration strings (`us`/`ms`/`s`/`m`/`h`);
other units stay numeric. A criterion set is an implicit AND and may reference each canonical metric at most
once; SLO and stop sets are independent. Enum-like names are case-insensitive after whitespace trimming, while
payload-like strings retain their declared case.
_Avoid_: Metric expression string, duplicate-statistic condition, free-form formula

**Trial Candidate Demand**:
The explicit typed amount of measured Workload Candidates requested by a Trial plan: either one fixed
positive count or a positive multiplier of that Trial's concurrency. It belongs to Trial planning and is
expanded into Selection Demand only after Point and Repetition Allocation are known; per-Point count lists,
implicit interpolation, and an `all` demand are not supported.
_Avoid_: Selection filter, selector cap, Turn count

**Selection**:
The immutable ordered set of candidate identities produced by applying one Selection Policy and Selection
Demand to one Prepared Dataset, together with identity and provenance sufficient to reproduce and audit
the choice. It is frozen into Prepared Workload ranks and metadata rather than published as a separate data
artifact, and it never duplicates complete request payloads.
_Avoid_: Selection Policy, Prepared Workload, selected dataset copy

**Prepared Dataset**:
The immutable, Selection-independent canonical population produced after source loading and normalization
or a Generation Mode. It authoritatively validates the complete Dataset Selection Scope, including records no
later Selection chooses, and self-contains complete canonical records plus Profile-declared Session Membership
and Request Projection facts sufficient to derive Workload Candidates, repeat Selection, and materialize the
chosen workload without the source Profile, Dataset Loading Module, or raw source representation. Its public
boundary is an identity-bearing artifact reference plus preparation facts; normalized rows remain an internal
bounded stream. Candidate
query results are not separately persisted inside it.
_Avoid_: Partially validated selection, selected workload, Prepared SQLite DB, Provider cache

**Prepared Workload**:
The immutable, Selection-specific workload materialized from one Prepared Dataset after candidate order
and filtering are frozen. It contains one uniform collection of Execution Sequences, each with one or more
ordered Turn request templates and localized media that have passed the selected target Protocol's capability
checks, and may be shared read-only by multiple Trials. A Protocol later combines each template with Trial
request controls and, for multi-Turn Sequences, runtime context to produce the final wire body.
_Avoid_: Prepared Dataset, Selection, separate request/session artifacts, HTTP request batch

**Prepared Workload Rank**:
The zero-based dense position of one final selected Candidate within one Prepared Workload, assigned after
filtering, priority, quota, and Selection Demand are complete. It is an internal Allocation address rather
than Candidate identity, source order, raw row position, or Parquet physical order.
_Avoid_: Dataset Source Order, Candidate ID, display order, physical row number

**Trial Allocation**:
The complete immutable assignment of Prepared Workload Ranks to one Trial's warmup and measured phases,
frozen before the Trial starts for both fixed Trial descriptions and adaptive Trial demands. It alone owns the
Pool cursor, reuse, exhaustion, ordered rank ranges, and their identity; adaptive search only supplies the next
demand. Each assignment creates a new Logical Request or Session, and the Trial never extends its Allocation
during execution.
_Avoid_: Selection, candidate copy, runtime cursor growth

**Run Provenance**:
The traceable fact set that identifies how one Run was prepared and executed, including its effective
execution configuration, Prepared Dataset and selection identity, frozen module and adapter bindings,
scheduling and formula contracts, and relevant runtime facts. Its canonical identity determines whether
an interrupted Run is retained for audit, but a new Run is required for every re-test.
_Avoid_: Run metadata, result schema, display summary

**Sweep Point Evidence**:
The versioned fact set produced by aggregating the Trials at one Sweep Point, including statistics,
qualification, availability, and valid, expected, and missing sample counts. It does not replace the
underlying Trial facts.
_Avoid_: Trial summary, display summary, metric formula

**Workload Preparation**:
The pre-execution lifecycle stage that turns declared data and workload intent into a frozen,
protocol-independent Execution Plan. It includes Trial Preparation and ends before wire encoding or any Attempt.
_Avoid_: Generic data processing, Load Execution, HTTP request construction, protocol wire body

**Dataset Load/Normalization**:
The fixed first sub-stage of Workload Preparation that resolves the declared source, Profile, and tokenizer
resources and converts accepted source records into the Canonical Dataset contract with auditable rejections.
It does not select candidates, schedule Trials, or construct protocol request bodies.
_Avoid_: Selection, Prepared Workload, Runtime feed

**Selection/Materialization**:
The fixed second sub-stage of Workload Preparation that applies Selection Demand to a Canonical Dataset,
validates the selected Protocol capabilities, and materializes the ordered Prepared Workload and request
controls consumed by Load Execution. It cannot change Selection identity or perform runtime scheduling.
_Avoid_: Dataset normalization, Trial execution, response decoding

**Target Preflight**:
A bounded Workload Preparation exchange with the target used only to resolve authoritative model identity,
health, capabilities, or diagnostics required by an Execution Plan. It creates no Logical Request or Attempt
and its traffic, latency, and outcome are excluded from benchmark performance results.
_Avoid_: Warmup, benchmark request, Load Execution

**Preparation Execution**:
One auditable invocation of Workload Preparation, identified before processing starts and completed or
failed independently of any Run. It retains sanitized stage, identity, count, and resource diagnostics
and links successful immutable preparation artifacts while incomplete payload artifacts are discarded.
_Avoid_: Run, Prepared Dataset, terminal error log

**Sensitive Preparation Artifact**:
Any local preparation artifact containing canonical payload, user-associated data, or media, including a
Prepared Dataset, Prepared Workload, or Prepared Media Store. It is governed by private access, explicit
cache retention, leases, and payload-free diagnostics rather than ordinary report retention.
_Avoid_: Result Projection, harmless cache file, anonymized hash

**Execution Plan**:
The immutable output of Workload Preparation that identifies a Prepared Workload, frozen bindings, and
either fixed Trial allocations or a bounded adaptive planning contract needed by Load Execution. It is the
sole lifetime owner of every preparation artifact it references and releases them together; an adaptive plan
may derive its next Trial only from a versioned Result Projection, while Load Execution consumes frozen Trial
execution inputs rather than preparation artifact internals.
_Avoid_: HTTP request batch, mutable runtime state, configuration file

**Trial Preparation**:
The part of Workload Preparation that derives Trial descriptions, warmup rules, and Selection Demand
before Selection, materializes the resulting Prepared Workload, and then freezes Trial Allocation against
its ranks without changing its request templates.
_Avoid_: Trial execution, runtime scheduling, measured phase

**Feed Plan**:
The immutable part of an Execution Plan that identifies one Trial's ordered Prepared Workload rank ranges,
prefetch bounds, completion boundary, and request-control overlays without holding live I/O resources.
_Avoid_: Workload Feed, SQLite cursor, runtime queue, single-window assumption

**Workload Feed**:
The Load Execution adapter that opens a bounded, read-only stream over one Feed Plan and its self-contained
Prepared Workload, which is its only data artifact input. Its cursor, queue, worker, backpressure, and
starvation diagnostics are Trial-scoped runtime state.
_Avoid_: Feed Plan, dataset preparation, Selection query

**Input Starvation**:
The terminal client-side invalidation of a Trial when its bounded streaming data pipeline cannot supply
a selected input by the time workload demand requires it. Its partial facts remain diagnostic evidence
but are excluded from performance and capacity conclusions.
_Avoid_: Target underperformance, source exhaustion, hidden feed wait

**Data Supply Envelope**:
The qualified row-rate and payload-byte-rate that the bounded data pipeline can sustain for a declared
input profile without Input Starvation or memory-limit violation. Each Run calibrates its exact selected
data path and must retain supply headroom over expected or warmup-observed consumption before measurement.
_Avoid_: Target throughput, one-time scan speed, unbounded producer benchmark

## Configuration and Dataset Generation

**Benchmark Definition**:
A complete declared configuration for preparing and executing benchmark Trials, including target, dataset,
workload, selection, quality, result destinations, and explicit `run`/`execution` Plugin Activations. `host`
Activations belong to Host Definition. It describes intended execution and is not itself a Run, a result report,
or an Execution Plan.
_Avoid_: Benchmark Case, Run, result database, command plan

**Configuration Source**:
One of the YAML document, an advanced path override, or a direct command-line value used to declare a
Benchmark Definition. When multiple sources name the same field, the direct command-line value is authoritative,
followed by the advanced path override and then the YAML document.
_Avoid_: Configuration layer, fallback configuration, TOML configuration

**Direct CLI Value**:
A command-line overlay for one Benchmark Definition field, addressed by a Chassis path, a required-slot
Contract (`dataset`, `workload`, `protocol`, `selection`), or an Activation Name for multi-provider slots.
The value uses the same YAML literal as the document field and is validated against the selected Plugin's
Configuration Schema after Plugin identity is known. It may be supplied without a YAML document, cannot carry
secrets, and has precedence over advanced path overrides and the YAML document. It is not a per-leaf argparse
catalog and does not address Activations by list index.
_Avoid_: CLI patch, environment override, command plan, Activation index path, implicit Plugin without an explicit plugin flag

**API Key Set**:
The request-time set of one or more target API keys supplied through the process environment. A single key uses
`PERF_TARGET_API_KEY`; multiple keys use `PERF_TARGET_API_KEYS` as comma-separated values with surrounding
whitespace ignored, and the two variables are mutually exclusive. Selection weights are not secret and belong to
the Protocol Activation configuration rather than the environment.
_Avoid_: Credential Profile, API key in Benchmark Definition, persisted secret

**API Key Selection Policy**:
The request-time rule that chooses one member of an API Key Set for each outbound request. The supported policies
are `random` and `round-robin`, configured by the Protocol Activation with `round-robin` as the default; the
selected key is emitted as the Bearer Authorization value.
_Avoid_: Request scheduler, workload randomization, credential rotation

**Dataset Statistics**:
Descriptive facts about a prepared dataset, such as unit counts, token-length distributions, turns, and
rejections, produced without invoking the target service.
_Avoid_: Benchmark result, qualification evidence

**Declared Generation Distribution**:
A strictly typed distribution explicitly configured to generate workload facts without learning its
parameters from another dataset, including constant, uniform, normal, Poisson, Zipf, weighted, and mixture.
_Avoid_: Open generation mapping, empirical fallback, observed profile

**Source Token Stream**:
The deterministic sequence formed by applying the resolved tokenizer to a Canonical Text Source in its
preserved order. Generation consumes stable ordinal-mapped token windows and deterministically cycles the
stream when exhausted; a source with no usable text tokens is invalid.
_Avoid_: Raw scalar scan, random token pool, protocol serialization, preserved dataset records

**Text-token Generation**:
Generation of workload text from stable configured-length windows of a Source Token Stream, without
learning the source dataset's length, structure, or conversation distributions.
_Avoid_: Raw corpus reader, Dataset replay, Empirical-random Generation

**Empirical-random Generation**:
Generation of new canonical workload data by sampling a bounded Empirical Workload Model derived from
normalized source data, including correlated structure, semantic lengths, token features, and tool use.
_Avoid_: Empirical Generation Plugin, raw dataset sampling, independent length histograms

## Architecture Deepening Vocabulary

**Durable Fact Acceptance**:
The point at which an immutable Host Event is accepted for authoritative fact persistence and becomes
recoverable evidence. Acceptance precedes later fact-family projection; duplicate events are ignored by
identity, while accepted events retain their ordering and provenance.
_Avoid_: Event publication, completed fact, Result Projection

**Trial Progress Decision**:
A typed Chassis decision describing one validated next transition from a frozen Trial runtime view,
including admission, Attempt, Session, or terminal progress. It carries no mutable runtime ownership.
_Avoid_: Policy Plugin, scheduler implementation, runtime state mutation

**Trial Terminalization**:
The Chassis rule that closes Logical Request, Attempt, Session, and Trial lifecycle with one ordered
terminal outcome after completion, retry, cancellation, or drain. It preserves fact completeness and
event ordering.
_Avoid_: Cleanup callback, failure log, partial completion

**Trial Execution Summary**:
The bounded immutable summary returned by `LoadEngine.run_trial` after Runtime cleanup. It contains counters,
terminal status, and resource-bound facts; authoritative per-request, Attempt, Session, and event evidence is
persisted through the Host Event flow and is not returned as an ever-growing collection.
_Avoid_: Request result list, event archive, mutable runtime state

**Prepared Workload Materialization**:
The Workload Preparation activity that turns a frozen Selection into complete Execution Sequences and
stores them as a Sensitive Preparation Artifact, validating Protocol capabilities while preserving
Selection identity and rank allocation. It freezes Request Templates and Request Controls rather than final
wire request bodies; a Protocol Plugin combines them with Runtime-supplied Session context and Attempt controls
when an Attempt executes.
_Avoid_: Selection, runtime request encoding, source dataset copy
# Benchmark qualification additions

- Fixed workloads validate initial dataset/session cardinality before network I/O.
- Runtime tail underfill remains in overall facts and is excluded from occupancy steady windows.
- Capacity and sweep points require both an available steady window and healthy client diagnostics.
- Remote tokenizer/dataset resources are prepare-time Runtime Artifact Cache or Dataset Loading Hub acquisitions, never release assets; Hub dataset locators may omit `@revision` (ADR-0084).
- LongAlpaca, legacy/swift ShareGPT and OpenAI Responses are canonical plugins; SWE-Smith is excluded.
