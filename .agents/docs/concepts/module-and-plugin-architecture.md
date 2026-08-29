# Module and Plugin Architecture

## Purpose

This document is the internal source of truth for the physical package layout,
module ownership, and Plugin seams. The layout must make a module's responsibility
visible without reading its implementation.

The migration policy is a direct rewrite: old import paths, compatibility aliases,
facades, fallback implementations, and transition modules are removed. All callers,
tests, documentation, and entry points move to the new ownership model in the same
change.

## Architecture vocabulary

- **Benchmark Chassis**: the fixed platform semantics shared by every benchmark:
  lifecycle, provenance, resource bounds, runtime state, durable facts, and Plugin
  hosting. It is a system-wide concept, not a generic `base/` directory.
- **Core**: dependency-free domain vocabulary and stable runtime contracts.
- **Engine**: the Trial execution kernel. It decides when work is admitted,
  dispatched, retried, cancelled, and terminalized.
- **Application**: the only Composition Root. It resolves and freezes all inputs
  before calling the Engine.
- **Plugin Host**: Catalog, Activation, Contract Binding, and typed Host Contracts.
- **Plugin**: an independently selectable capability with one configuration root,
  identity, lifecycle, and failure fate.
- **Policy**: a typed decision rule used inside a Plugin or the Chassis. A Policy is
  not independently discovered or activated.

## Ownership rules

## Chassis and Plugin boundary

The **Benchmark Chassis** is the fixed platform, not another Plugin family. Its
implementation is intentionally distributed across `core/`, `config/`, `datasets/`,
`engine/`, `protocols/`, `results/`, `resources/`, and the Application Composition
Root. A new `base/` or catch-all `chassis/` package must not be introduced merely to
make the word Chassis visible.

The Plugin Host is the one explicit Chassis-to-Plugin seam. It owns:

1. the family-specific abstract Plugin contract;
2. the descriptor and startup Catalog;
3. Activation and Contract Binding;
4. the typed Host Contract returned by a Plugin factory.

The Chassis depends on these abstractions through the Host seam, but the stable
`core/` domain layer does not depend on Plugin ABCs or concrete Plugin packages.
There is no universal `Plugin` ABC: Dataset, Workload, Protocol, Delivery, Selection,
Observation, and Loader have different inputs and lifecycles.

The minimum legitimate Plugin path is:

```text
strict plugin config
  -> family Plugin contract
  -> descriptor/catalog validation
  -> frozen Activation
  -> typed Host Contract
  -> Chassis module execution
```

`PluginGraph` and `ContractBinding` record the frozen composition and provenance;
they must not become a second runtime Plugin system. Private Policies and Components
are implementation details of the owning Plugin or Chassis module, not independently
activated Plugins.

### Core

`core/` contains only stable domain types and standard-library-compatible logic:

- request, response, session, workload, and result contracts;
- immutable domain events and runtime protocol messages;
- domain errors;
- freeze, provenance, memory, and deterministic randomness primitives.

Core does not import application, engine, Plugin implementations, HTTP, SQLite,
CLI, or report code.

### Scheduling specifications

`scheduling/` contains public scheduling configuration and reusable distribution
definitions:

- workload mode configuration;
- think-time, admission, cancellation, and retry configuration;
- distribution schemas and compilation;
- shared stochastic configuration types.

It does not contain the Trial loop or mutable runtime policies.

### Engine

`engine/` owns one Trial execution interface:

```python
summary = await LoadEngine.run_trial(trial_input)
```

The Engine owns:

- the async Trial loop and tick ordering;
- Attempt, Session, timer, drain, retry, and cancellation state;
- admission and arrival execution;
- typed commands and state transitions;
- execution summaries.

The Engine consumes frozen `TrialInput` and resolved Policies. It does not parse
raw user configuration, open SQLite, serve HTTP, or discover concrete Plugins.

### Application

`application/` remains the Composition Root. It owns Run-level orchestration:

- compile and validate the Benchmark Definition;
- resolve Plugin Activations and freeze the Plugin Graph;
- prepare datasets, selections, allocations, and bounded feeds;
- construct `TrialInput`;
- invoke `TrialPhaseExecutor` and `LoadEngine`;
- observe, persist, project, and expose Run state.

Application modules may depend on Engine interfaces, but must not import Engine
private implementation objects such as `_ResolutionPlan`.

### Plugin Host and Plugins

The Plugin Host owns the extension seam:

```text
Plugin family contract
  -> PluginDescriptor
  -> Catalog registration/discovery
  -> PluginActivation
  -> typed Host Contract
  -> Chassis execution
```

`plugins/host/` contains:

- `catalog.py`: discovery, descriptor validation, activation, and provider creation;
- `activation.py`: frozen Activation and Contract Binding values;
- `contracts.py`: Chassis-owned typed Host Contracts.

`plugins/<family>/contract.py` contains only that family's abstract Plugin contract.
Concrete identities live under `plugins/<family>/<identity>/`.

The Chassis connects to Plugin ABCs through Catalog and typed Host Contracts. Core
does not depend on Plugin ABCs, and Engine does not depend on concrete Plugin
identities.

## Plugin-only extension rule

Adding a Plugin to an existing family and an existing Host Contract must require
only a new package under `plugins/<family>/<identity>/`. The package owns its
`plugin.py` entry object, strict configuration schema, and family-specific
implementation files such as `recipe.py`, `policy.py`, `runtime.py`, or `render.py`.

The in-tree discovery path must scan the Plugin family packages in stable sorted
order. It must not contain a hand-maintained roster in:

- `plugins/__init__.py`;
- `plugins/dataset/__init__.py`;
- `plugins/protocol/__init__.py`;
- `plugins/loader/__init__.py`; or
- Engine resolution modules.

The scanner discovers a package's standard `PLUGIN` entry object and registers its
descriptor through the existing Catalog seam. Adding `plugins/dataset/new_set/` or
`plugins/protocol/new_api/` therefore does not require changing `application`,
`engine`, `config`, or another existing Plugin package.

This rule has a deliberate limit: adding a new Plugin *family* or a new Host
Contract is a Chassis change, because it changes the host interface, cardinality,
lifecycle, or executor. Adding an external distribution still requires that
distribution's own entry-point metadata; that is packaging metadata, not a
repository source change.

Loader discovery follows the same package-only rule but remains a separate
physical-format/provider registry. It must not be merged into Benchmark Activation
or the ordinary Plugin Catalog.

## Module connection mechanisms

There is no generic cross-module data bus and no service locator. Each connection
has a specific owner and data shape:

- **Discovery connection**: Python entry points and deterministic in-tree package
  discovery call Plugin registration at process start. This is control-plane
  discovery, not a runtime message bus.
- **Configuration connection**: `Catalog.activate(...)` validates raw configuration
  into an immutable `PluginActivation`. `ContractBinding` records which Activation
  satisfies each Host Contract Slot.
- **Compile connection**: `Catalog.bind(...)` calls a family Plugin ABC and returns
  a `PluginBinding` that owns a typed Host Contract such as `WorkloadCompilation`,
  `ProtocolProvider`, `SelectionCompilation`, or `DatasetConfig`.
- **Execution connection**: Application constructs frozen `TrialInput`; Engine
  consumes it through `LoadEngine.run_trial(...)`. Policies return typed commands;
  they do not mutate Engine state directly.
- **Observation connection**: immutable Chassis Host Events are published through
  `EventPublisher` and consumed by telemetry, fact ingestion, and reports.
  Subscribers cannot control or mutate the runtime through events.
- **Process connection**: `RuntimeCommand`/`RuntimeEvent` in
  `core/runtime_protocol.py` is only for the Coordinator/Runtime Adapter process
  protocol. It is not a replacement for Host Events or a Plugin bus.

The principal handoff structures are frozen dataclasses, NamedTuples, and typed
Protocols: `PluginActivation`, `PluginBinding`, `ContractBinding`, `PluginGraph`,
`WorkloadCompilation`, `TrialInput`, `RequestSpec`, `RequestResult`, and persisted
fact types. Every handoff must name its stage and owner.

### Plugin family exceptions

The Plugin families do not all have the same runtime shape:

- Dataset Plugins own dataset identity, recipe, Profile capabilities, and source
  normalization. The bounded canonical preparation pipeline remains Chassis-owned.
- Workload Plugins own user-facing load-shape configuration and compile it into
  `WorkloadCompilation`; their private policies must be handed to the Chassis through
  that typed compilation instead of being rediscovered by Engine.
- Protocol Plugins may own substantial wire runtime code, encoders, and response
  parsing because they are the wire-runtime exception.
- Delivery and Observation Plugins return typed reporter, exporter, sink, telemetry,
  or analyzer definitions; they do not own Run or Trial state.
- Loader Plugins are physical source-format/provider adapters. Their discovery and
  suffix/URI dispatch path is separate from Benchmark Activation and must not be
  forced into the ordinary run Plugin lifecycle.
- Selection Plugins compile selection configuration; selection execution and prepared
  artifacts remain Chassis-owned.

This prevents the physical `plugins/` grouping from being mistaken for one shared
runtime layer. A Plugin package owns one capability; a Chassis module may execute
the resulting contract outside the Plugin package.

## Current implementation evidence

The current code already contains most of the intended seam:

- [plugins/host/catalog.py](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/plugins/host/catalog.py)
  defines `PluginDescriptor`, Catalog discovery, schema validation, and `bind(...)`.
- [plugins/host/activation.py](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/plugins/host/activation.py)
  separates normalized `PluginActivation` values from runtime `PluginBinding` providers.
- [config/benchmark_definition.py](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/config/benchmark_definition.py)
  activates configured Plugins and creates typed `Dataset`, `Workload`, `Protocol`,
  `Selection`, delivery, and observation providers before Run execution.
- [plugins/host/contracts.py](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/plugins/host/contracts.py)
  defines Chassis-owned values such as `WorkloadCompilation`, rather than exposing
  concrete Plugin instances to the Engine.
- [application/composition/assembly.py](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/application/composition/assembly.py)
  freezes the resolved `PluginGraph` used by a Run.

The resulting boundaries are explicit:

- [application/composition/scheduling_plan.py](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/application/composition/scheduling_plan.py)
  consumes public resolution data and constructs frozen `TrialInput` values outside
  the Engine loop.
- [engine/resolution/workload.py](/Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/engine/resolution/workload.py)
  owns workload-mode resolution without importing concrete Workload Plugin modules.
- Family contracts live in `contract.py`; concrete identities live in `plugin.py`.
  Stable package discovery owns registration, so family `__init__.py` files contain
  no concrete identity roster.
- Runtime ready-selection policy lives in `engine/policies/ready_selection.py`;
  `scheduling/` contains configuration specs and distributions.

## Naming rules

- Name a module by responsibility and lifecycle: `scheduling_plan.py`,
  `execution.py`, `resolution.py`, `contract.py`, `catalog.py`, `runtime.py`,
  `projection.py`.
- Do not use `base.py`, `components.py`, `helpers.py`, or a bare `scheduling.py`
  when the module has a more precise owner.
- Use `contract.py` only for a family Plugin contract or a stable Host Contract;
  use `plugin.py` for a concrete Plugin identity and factory.
- Use `policy.py` or `policies.py` only for typed decision rules; Policies are not
  Catalog entries.
- Keep `summary` names stage-specific: `TrialExecutionSummary` is Engine output,
  `TrialReportSummary` is result projection output.

## Logging and diagnostics

Every lifecycle seam must emit structured logs with `logging.getLogger(__name__)`.
The goal is detailed diagnosis without changing benchmark semantics or leaking
benchmark content.

- `INFO` records process startup/shutdown, Plugin discovery completion, Definition
  compilation, Run start/end, Trial start/end, phase transitions, preparation and
  projection completion, and major resource acquisition/release.
- `DEBUG` records module entry/exit, selected Plugin identities and versions,
  Contract Slot bindings, normalized configuration keys, resolution decisions,
  allocation counts, feed windows, queue and in-flight high water, state-transition
  reasons, timer/permit decisions, persistence batches, projection inputs, cleanup
  stages, durations, and exception context.
- `WARNING` records optional capability failure, unavailable diagnostics, rejected
  non-fatal inputs, and cleanup degradation. `ERROR` records a failed required
  lifecycle or persistence operation with its redacted exception.
- Logs use stable event names and fields such as `run_id`, `trial_id`, `phase`,
  `plugin`, `contract`, `scope`, `count`, `duration_ms`, and `reason`; values that
  identify secrets or user content are redacted.
- Never log API keys, credentials, prompts, response bodies, raw tokens, full
  arbitrary Plugin configuration, or unbounded per-request payloads. High-frequency
  Engine decisions use DEBUG and bounded/sampled ordinal fields so logging cannot
  become the benchmark's dominant work.
- Tests must verify representative lifecycle logs and assert that secret-bearing
  values do not appear in captured output.

## Target physical layout

```text
perf_benchmark/
├── core/                         # stable, dependency-free domain foundation
├── config/                       # user configuration and Benchmark Definition
├── scheduling/                   # scheduling specs and distributions
│   ├── specs.py                  # current models.py
│   └── distributions.py
├── engine/                       # Trial execution kernel
│   ├── kernel/
│   ├── policies/
│   ├── resolution/
│   └── support/
├── datasets/                     # canonical dataset preparation and artifacts
├── results/                      # facts, projection, reporting, synchronization
├── protocols/                    # transport runtime and wire contracts
├── resources/                    # resource location and artifact acquisition
├── plugins/
│   ├── host/
│   ├── dataset/
│   ├── workload/
│   ├── protocol/
│   ├── selection/
│   ├── delivery/
│   ├── observation/
│   └── loader/
├── application/                  # Run Composition Root
│   ├── run/
│   ├── composition/
│   ├── preparation/
│   ├── execution/
│   ├── observability/
│   └── hosts/
├── cli/
└── tui/
```

## Current-to-target mapping

### Application

- `benchmark.py`, `run_service.py`, `run_control.py`, `run_events.py`, `worker.py`
  -> `application/run/`
- `composition/assembly.py`, `composition/plugin_execution.py`
  -> `application/composition/`
- `components.py` is removed during the breaking move; `composition/assembly.py` is canonical.
- `scheduling.py`
  -> `application/composition/scheduling_plan.py`
- dataset preparation, selection, allocation, tokenization, feed, canonical
  protocol/workload, and supply calibration
  -> `application/preparation/`
- `selection_assembly.py`, `trial_assembly.py`
  -> `application/preparation/`
- `load_executor.py`, `phase_execution.py`, `result_processor.py`
  -> `application/execution/`
- telemetry, host telemetry, observation bindings/exposition, health, diagnostics,
  profiler, and process metrics
  -> `application/observability/`
- `web_dashboard.py`, `ui_host.py`, and `web_assets/`
  -> `application/hosts/`

### Engine and scheduling

- `engine/kernel/load_engine.py`, `trial.py`, runtime states/types, progress,
  terminalization, and Attempt lifecycle
  -> `engine/kernel/`
- `engine/policies/arrival.py`, `admission.py`, `session.py`, `retry.py`,
  `cancellation.py`, and `ready_selection.py`
  -> `engine/policies/`
- `engine/resolution/workload.py`
  -> `engine/resolution/`
- `engine/support/clock.py`, `events.py`, `observers.py`
  -> `engine/support/`
- `core/randomness.py` is shared by Dataset generation and Engine Policies.
- `scheduling/specs.py` owns public scheduling configuration.

### Plugin packages

- `plugins/host/catalog.py`, `plugins/host/contracts.py`
  -> `plugins/host/`
- each family `base.py`
  -> `contract.py`
- each concrete Plugin package gets a `plugin.py` for its identity and factory;
  family-specific helpers remain beside it as `policy.py`, `runtime.py`,
  `recipe.py`, or `render.py` according to responsibility.
- family `__init__.py` files become package markers and discovery metadata only;
  concrete Plugin rosters are removed.
- `plugins/host/discovery.py` owns deterministic in-tree package scanning and
  `plugins/loader` keeps its independent Loader-definition scanning.

`plugins/dataset/<identity>/` owns Dataset identity, recipe, and normalizer. The
bounded canonical preparation pipeline remains Chassis-owned in `datasets/` and
`application/preparation/`.

## Cross-package data ownership

The same noun must have one owner at each lifecycle stage:

```text
raw source
  -> datasets preparation
  -> canonical records
  -> application selection/allocation
  -> frozen WorkloadFeed
  -> engine TrialInput
  -> core RequestSpec/RequestResult and Host Events
  -> results persisted facts
  -> results projection/report
```

- A Dataset Plugin does not own the global preparation store.
- A Workload Plugin does not own the Trial loop.
- A Protocol Plugin does not own admission, Session state, or result persistence.
- An Observation Plugin does not mutate Engine state.
- A Reporter/Exporter does not become a second metric authority.

This ownership rule is more important than whether two files happen to use the word
`workload`, `runtime`, or `policy`.

## Required runtime flow

```text
CLI/TUI/Web
  -> application.run
  -> application.composition
  -> application.preparation
  -> application.execution
  -> engine.LoadEngine
  -> core runtime contracts and events
  -> results facts and projection
```

Plugin resolution happens before execution:

```text
Benchmark Definition
  -> Catalog.activate(...)
  -> Catalog.bind(...)
  -> PluginBinding with typed Host Contract provider
  -> frozen PluginGraph
  -> frozen TrialInput
```

The Engine receives the last two values and never performs a second Plugin
resolution pass.

## Implementation sequence

1. Freeze the ownership map and update architecture assertions before moving files.
2. Define the package-only Plugin discovery convention and add tests proving a new
   family identity is found without editing a family roster or application code.
3. Add the `plugins/host/` split; move Catalog, Activation, and Chassis Host
   Contracts there. Rename family `base.py` files to `contract.py`, and concrete
   `__init__.py` entry implementations to `plugin.py`.
4. Remove repetitive concrete registration aliases with one host registration
   helper while preserving entry-point discovery, strict schemas, identity,
   lifecycle, criticality, and provenance.
5. `scheduling/specs.py`, `core/randomness.py`, and
   `engine/policies/ready_selection.py` now own their respective concerns.
6. `engine/resolution/workload.py` exposes one public Engine resolution input and
   no longer imports concrete Workload Plugin identities or controller modules.
7. `application/composition/scheduling_plan.py` uses public resolution interfaces
   and stays outside the Engine runtime loop.
8. Move Application files into `run/`, `composition/`, `preparation/`, `execution/`,
   `observability/`, and `hosts/`; move Engine files into `kernel/`, `policies/`,
   `resolution/`, and `support/`. Update all production, CLI, TUI, Web, and test
   imports in one breaking move.
9. Rename ambiguous runtime types:
   `TrialExecutionSummary` for Engine output and `TrialReportSummary` for result
   projection output. Keep Dataset, Workload, Protocol, Selection, Delivery,
   Observation, and Loader contracts distinct.
10. Add detailed structured INFO/DEBUG/WARNING/ERROR logs at every lifecycle seam,
    with redaction and bounded high-frequency logging; add caplog tests for
    lifecycle coverage and secret absence.
11. Delete old import paths, aliases, facades, fallbacks, and transition modules
    in the same breaking move; update every caller, test, entry point, and document.
12. Update internal ADR pointers and user-facing architecture documentation only
    after the code layout is stable; `.agents/` remains internal engineering material.
13. Run import-boundary, Plugin, loader, scheduling, Engine, phase, projection,
    resource, logging, and size-gate tests after each migration group, then run Ruff,
    compileall, `git diff --check`, and the complete non-E2E suite.

## Acceptance criteria

- Every module has one responsibility visible from its path and filename.
- There is one public Trial execution interface: `LoadEngine.run_trial(...)`.
- `application/composition/scheduling_plan.py`, generic Plugin `base.py` names, and
  `components.py` compatibility exports are gone.
- `core` imports no Engine, Application, Plugin, HTTP, SQLite, CLI, or report code.
- Engine imports no Application and no concrete Plugin identity.
- Plugin implementations cross the Chassis only through Catalog and typed Host
  Contracts.
- A Plugin's config, identity, lifecycle, and failure behavior remain independent.
- Loader discovery remains distinct from ordinary Benchmark Activation.
- No Engine module imports a concrete `plugins/<family>/<identity>` package.
- No Policy or Component is registered as a Host Plugin.
- Adding a Plugin to an existing family requires only files under its own
  `plugins/<family>/<identity>/` package.
- Adding a new family or Host Contract is explicitly classified as a Chassis
  change rather than hidden as a Plugin-only change.
- Old import paths, aliases, facades, fallbacks, and transition modules are deleted
  rather than retained.
- Lifecycle and decision logs are detailed, structured, redacted, and bounded;
  logging never emits secrets or unbounded request content.
- Full non-E2E tests, Ruff, compileall, import-boundary tests, and size gates pass.
