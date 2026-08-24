# Runtime, Workload Plugin, Component, and Observation Boundaries

Status: ready-for-agent
Triage: ready-for-agent

## Problem Statement

作为性能测试工具的使用者和维护者，我需要一个完整的 Workload Plugin 来表达一种可选的
负载模式，并希望 Benchmark Chassis 的 Runtime 只负责固定的调度、状态、事件流和事实
持久化语义。

当前代码仍遗留两套相互冲突的模型。新的 Plugin Catalog 已经支持完整的 Dataset、Workload、
Selection、Protocol 和 Result 能力；但应用层的旧 graph 仍把 workload-controller、arrival-policy、
admission-policy、ready-selection-policy、think-time-policy、context-policy、error-policy、
trial-planner 和 warmup-planner 暴露为独立 Slot。一个用户可见的 Workload 因此被拆成多个
可独立绑定的实现，Runtime 又从 graph 逐个读取这些绑定并重新拼装调度策略。

这种结构让 Runtime 依赖 Workload Plugin 的私有拓扑，使 arrival、admission、think-time、context、
error、warmup 等 Policy 获得错误的 Plugin 生命周期和配置边界，也会让 Run provenance 记录一组
并不存在的独立能力。ComponentGraph 的命名还暗示它保存 Component，而实际保存的是 Plugin
bindings。Web、headless、Load Engine、报告和遥测路径也需要共享同一冻结 Run Control，而不能
各自拥有一套调度或结果事实来源。

如果继续保留旧 graph，新增一种负载模式就必须同时维护多个 registry、Slot cardinality、策略
拼装和 Runtime 分支；用户也无法判断哪些配置属于 Workload Plugin，哪些属于固定 Chassis，哪些
只是 Plugin 内部 Component。最终会出现重复配置权威、隐式 fallback、运行中替换实现和不可
复现的指标来源。

## Solution

将公开运行图定义为冻结的 `PluginGraph`，它只保存真正的 Run-level Plugin bindings 和
Typed Host Contract cardinality。Workload Plugin 是一个完整的用户能力，拥有一种完整的负载
模式及其私有 arrival、admission、ready-selection、think-time、context、error、retry 和
warmup Policy。上述 Policy 可以继续作为可测试的 Component 存在，但不能被 Catalog 发现、
被用户独立选择或被 Runtime 直接绑定。

Run 组装流程固定为：

`Benchmark Definition -> Plugin Catalog -> Activation -> Contract Binding -> frozen PluginGraph -> Run Preparation -> LoadEngine.run_trial -> SQLite Facts -> Result Projection`

Workload Plugin factory 在 Run 组装期一次性产生规范化的 Workload Host Contract 输出。应用层
把该输出解释为冻结的 scheduling plan，并在进入 Load Execution 前创建私有 Component 实例。
`LoadEngine.run_trial(frozen TrialInput)` 只消费冻结输入，独占 Runtime clock、队列、timer、
Session/Turn/Logical Request/Attempt 状态、terminalization、bounded cleanup 和
`typed command -> applied state transition -> immutable Host Event` 事件流。

Protocol Plugin 负责完整 wire API 和 Response Event extraction；Output Chunk 是 Protocol 事件，
不是 Runtime 的第三种调度层。Web 和 headless 共享同一个 Run Host、Run Control、Preparation、
Load Execution 和 Result Processing 路径。Client Health、Target Diagnostics、Host Telemetry
是三个独立 Typed Host Contract。SQLite Result Store 是 Authoritative Fact Store 和 Projection
Store；Console、HTML、CSV/XLSX、远程投递和其他报告只读取 versioned Result Projection。

旧的细粒度公开 Slot、旧 graph 名称、兼容 facade、migration 和 fallback 都删除，不保留向后兼容。

## User Stories

1. As a benchmark operator, I want to select one complete Workload Plugin, so that I can describe a load mode without configuring private scheduling Policies.
2. As a benchmark operator, I want fixed-concurrency, request-rate, historical-replay, fixed-active-sessions, and session-request-rate to each be complete Workload capabilities, so that every mode has one identity and one failure fate.
3. As a configuration author, I want arrival behavior to be part of Workload configuration, so that arrival cannot be bound independently from the load mode that gives it meaning.
4. As a configuration author, I want admission behavior to be part of Workload configuration, so that independent requests and Sessions cannot accidentally share an incompatible admission implementation.
5. As a configuration author, I want ready selection, think time, context, and error behavior to be private Workload settings, so that their defaults and validation remain coherent.
6. As a configuration author, I want retry and warmup to be normalized with the Workload Plugin, so that retry and warmup cannot be configured with a different lifecycle than the load mode.
7. As a Plugin author, I want one strict configuration root for a Workload Plugin, so that every private Policy receives validated values from one source of truth.
8. As a Plugin author, I want the Workload factory to return a typed Workload Host Contract, so that Runtime never consumes a Plugin-private object or free-form dictionary.
9. As a Plugin author, I want private Components to remain independently unit-testable, so that hiding them from the public Catalog does not remove engineering seams.
10. As a Host maintainer, I want `PluginGraph` to contain only public Plugin bindings, so that graph inspection reflects user-selectable capabilities rather than internal topology.
11. As a Host maintainer, I want the graph to expose exactly one `workload` binding for a Run, so that the Run provenance has one complete Workload identity.
12. As a Host maintainer, I want protocol, middleware, observers, diagnostics, reporters, exporters, and result sinks to retain their declared cardinality, so that unrelated public capabilities remain composable without exposing Workload internals.
13. As an auditor, I want the graph manifest to exclude arrival-policy, admission-policy, ready-selection-policy, think-time-policy, context-policy, error-policy, workload-controller, trial-planner, and warmup-planner Slots, so that private Components cannot be mistaken for Contract Bindings.
14. As a benchmark operator, I want a missing Workload Activation to fail before Dataset I/O or target preflight, so that the Host never invents a default provider.
15. As a benchmark operator, I want duplicate or conflicting Workload providers to fail during Contract Binding, so that installation order and activation names cannot choose a hidden implementation.
16. As a benchmark operator, I want normalized Workload configuration and Plugin identity frozen before preparation, so that later Catalog changes cannot affect an active Run.
17. As a Runtime maintainer, I want `LoadEngine.run_trial` to be the only scheduling authority, so that Web and headless execution cannot drift into different lifecycle semantics.
18. As a Runtime maintainer, I want Runtime to consume a frozen TrialInput and not raw Benchmark Definition values, so that execution cannot reopen configuration or resolve a replacement Plugin.
19. As a Runtime maintainer, I want Runtime to own Session and Turn state, so that Workload Plugins can provide policy decisions without owning lifecycle state.
20. As a Runtime maintainer, I want Runtime to own Logical Request and Attempt identity, so that retries, cancellation, and terminal states remain consistent across all Workload modes.
21. As a Runtime maintainer, I want private Policy decisions to cross the Runtime boundary only as typed commands, so that a Policy cannot mutate Runtime state or publish an untyped event directly.
22. As a Runtime maintainer, I want every accepted command to produce an applied state transition and immutable Host Event, so that event flow is auditable and cannot bypass state ownership.
23. As a Protocol Plugin author, I want Output Chunk to remain a response-observation event, so that a Protocol can report streaming output without becoming a scheduler.
24. As a benchmark operator, I want chunk-triggered cancellation to affect only the addressed Attempt, so that concurrent Logical Requests and Sessions remain isolated.
25. As a benchmark operator, I want completion, failure, timeout, and cancellation to have fixed terminal precedence, so that Workload Plugins cannot redefine measured outcome semantics.
26. As a Web operator, I want the Web Host to submit the same Run Control consumed by headless execution, so that presentation does not alter preparation, scheduling, facts, or reports.
27. As a headless operator, I want CLI execution to use the same frozen PluginGraph and Load Engine path as Web execution, so that automation and interactive Runs are equivalent.
28. As an observability operator, I want Client Health, Target Diagnostics, and Host Telemetry to be separate Typed Host Contracts, so that availability and failure provenance remain independent.
29. As an observability operator, I want a failed optional telemetry integration to retain diagnostics without replacing Protocol or Workload behavior, so that observation failure cannot silently change benchmark semantics.
30. As a result consumer, I want raw execution facts written only to the Authoritative Fact Store, so that no reporter, exporter, or telemetry path becomes a competing fact authority.
31. As a result consumer, I want Result Projection to be the only input to Console, HTML, CSV/XLSX, and remote delivery, so that all outputs share one formula version and metric definition.
32. As an auditor, I want private Workload Component identities and normalized settings represented inside the frozen Workload plan, so that a Run remains reproducible without presenting them as public Plugin Activations.
33. As a security-conscious operator, I want secrets, prompt bodies, and response bodies excluded from PluginGraph manifests and Run provenance, so that architecture metadata is safe to retain.
34. As a maintainer, I want old fine-grained Slot names to fail explicitly, so that stale callers are discovered instead of silently routed through a compatibility layer.
35. As a maintainer, I want no migration, alias, or fallback implementation, so that there is one long-term architecture rather than two concurrent authorities.
36. As a maintainer, I want tests to assert public behavior at the highest available seam, so that private registry layout can change without weakening contract coverage.
37. As a maintainer, I want every built-in Workload Plugin to pass the same vertical-slice tests, so that a new mode cannot bypass freezing, preparation, Runtime, facts, or projection rules.
38. As a maintainer, I want illegal Workload/Protocol/Profile combinations rejected before target I/O, so that capability failures are deterministic and cheap.
39. As a release maintainer, I want static checks and non-E2E regression tests to pass after the boundary change, so that graph renaming does not hide application handoff errors.

## Implementation Decisions

- `PluginGraph` is the public frozen Run graph. Its bindings represent activated Plugins and
  Chassis-owned Contract Slots only. The graph does not contain private Component bindings.
- The public exclusive Workload Slot has cardinality `1..1`. Its binding records the complete Workload
  Plugin identity, version, criticality, normalized configuration, and manifest provenance.
- The Workload Host Contract is the only public scheduling capability. Its output is a Chassis-owned,
  frozen workload compilation that includes trial planning inputs, warmup, cancellation, retry, and the
  complete mode-specific scheduling configuration.
- Arrival, admission, ready selection, think time, context, error, retry, and warmup implementations
  remain private Workload Components. Their registries may exist as internal construction registries,
  but they are frozen as implementation dependencies and are never exposed through PluginGraph or
  independent Activation cardinality.
- Trial and warmup planners are private Workload Components. Trial assembly receives their frozen
  inputs from the Workload compilation rather than reading `trial-planner` or `warmup-planner` graph
  bindings.
- The application composition root resolves the Workload Plugin once, validates Profile unit-kind and
  Protocol capability compatibility, creates the PluginGraph, and freezes the Run Snapshot before
  external I/O.
- Scheduling resolution is a Run assembly value. It creates private Components once per frozen
  Workload interpretation and supplies Runtime-facing policy objects through `ResolvedSchedulingPolicy`.
  Runtime never resolves a registry name from raw configuration.
- `SchedulingResolution.apply_to` may replace only the public Workload binding in a PluginGraph view;
  private scheduling Components are not installed as graph Slots.
- Runtime-facing `ResolvedSchedulingPolicy` retains a bounded identity manifest for audit and hashing,
  but that manifest is an internal Workload plan record, not a list of public Contract Bindings.
- The Runtime owns clock, queue, timer, Session map, Turn state, Logical Request identity, Attempt
  lifecycle, cancellation, drain, terminalization, cleanup, and event publication. Workload Components
  return typed decisions and do not mutate these resources.
- Protocol Plugins own endpoint, authentication, headers, encoding, decoding, error classification, and
  standard Output Chunk extraction. Output Chunk can trigger Runtime cancellation but cannot schedule a
  server-side generation step.
- Web and headless Hosts share one Run Control and one preparation/execution/result path. They may differ
  in presentation and transport of commands, not in lifecycle or fact semantics.
- Client Health, Target Diagnostics, and Host Telemetry retain separate Typed Host Contracts, identities,
  sampling windows, availability states, and failure provenance. Shared sampling primitives do not merge
  their authority.
- SQLite remains the single Authoritative Fact Store and Result Projection store. Reporters, exporters,
  analyzers, and result sinks consume read-only projections and cannot rewrite raw facts or metric rules.
- Existing internal application field names and handoff types are renamed from ComponentGraph semantics
  to PluginGraph semantics where they describe the graph itself. Persistent fact column names are not
  changed merely for terminology.
- Legacy public Slot names and independent Policy configuration are removed. No compatibility facade,
  migration path, alias, fallback provider, or name-tail dispatch is introduced.
- The change is implemented as one vertical slice: compile a Definition, freeze the PluginGraph, prepare
  a dataset and selection, assemble a Trial, execute it through `LoadEngine.run_trial`, persist facts,
  create a Result Projection, and exercise the same path from both Web and headless Host entry points.

## Testing Decisions

- Tests assert external behavior at the highest stable seam. They verify normalized contracts, graph
  manifests, frozen identities, lifecycle outcomes, persisted facts, projections, diagnostics, and
  explicit failures; they do not lock in private registry container shapes or helper call order.
- The primary integration seam is Definition compilation through Plugin Catalog activation into a frozen
  PluginGraph. Tests must prove exactly one Workload binding and the absence of all retired scheduling
  Policy Slots.
- Workload Plugin conformance tests enumerate fixed-concurrency, request-rate, historical-replay,
  fixed-active-sessions, and session-request-rate. Each case verifies strict configuration, normalized
  output, unit-kind compatibility, and complete Workload identity.
- Scheduling tests use the existing `resolve_scheduling_resolution` and `resolve_trial_input` seams to
  prove that private Policy Components are created from frozen Workload input, receive isolated Runtime
  instances, preserve deterministic randomness, and cannot be selected from PluginGraph.
- Runtime tests use `LoadEngine.run_trial` and the existing event/fact ingestion seam to verify Session,
  Turn, Logical Request, Attempt, retry, cancellation, terminal precedence, bounded cleanup, and event
  ordering across independent and Session workloads.
- Protocol tests use the existing decoding and observer seams to verify Output Chunk semantics and prove
  that chunk observation does not create a new Runtime scheduling layer.
- Host tests verify Web and headless commands converge on the same Run Control, frozen PluginGraph,
  execution path, SQLite facts, and Result Projection.
- Observation tests verify that Client Health, Target Diagnostics, and Host Telemetry have independent
  Typed Host Contracts, provenance, optional failure behavior, and no authority over benchmark facts.
- Result tests verify that Console, HTML, CSV/XLSX, and remote delivery read only versioned Result
  Projections and cannot derive competing metrics from Online Observation or raw facts.
- Negative tests reject retired independent Policy Slots, missing or duplicate Workload providers,
  incompatible Profile/Workload/Protocol capabilities, graph mutation after freezing, and attempts to
  activate a fallback implementation.
- Prior art is the existing Plugin Definition, Workload Plugin, component-freeze, trial preparation,
  Runtime handoff, adaptive scheduling, protocol capability, result projection, and fact-ingestion test
  suites. New tests should extend those seams instead of introducing a second orchestration harness.
- Required quality gates are `uv lock --check`, Ruff, Python compilation, focused vertical-slice pytest,
  non-E2E regression pytest, and `git diff --check`. Docker-dependent E2E tests remain environment-gated
  and are reported separately from local architecture verification.

## Out of Scope

- Adding new workload modes, Protocols, Dataset Profiles, Selection algorithms, exporters, or telemetry
  integrations beyond the boundary migration.
- Replacing the fixed Benchmark Chassis with a user-installable Runtime Plugin or external scheduler.
- Exposing Session, Turn, Attempt, Output Chunk, or telemetry samples as independently selectable Plugin
  categories.
- Changing benchmark metric formulas, terminal semantics, SQLite schema semantics, or Result Projection
  contracts except where required to remove retired Plugin Slot provenance.
- Introducing a generic event bus, service locator, dependency injection container, Plugin dependency
  graph, hot reload, process sandbox, or marketplace.
- Preserving legacy configuration, old graph names, independent scheduling Policy bindings, aliases,
  migrations, or fallback providers.
- Allowing reporters, exporters, analyzers, result sinks, Online Observation, or telemetry integrations
  to become metric authorities.
- Treating Output Chunk as a scheduler or allowing Protocol Plugins to control server-side generation.
- Changing persistent `component_graph_hash` fact-column naming solely for terminology.
- Solving Docker daemon availability or adding new E2E infrastructure.

## Further Notes

- The accepted Runtime/Plugin/Component and Observation Boundaries ADR is normative for this spec.
- The Workload Plugin boundary follows one user capability, one configuration root, one lifecycle, and
  one failure fate. Internal decomposition is permitted only when it remains private to that boundary.
- `PluginGraph` naming is intentional: the graph is a frozen set of public Plugin bindings, while
  Components are private implementation parts owned by a Plugin or fixed Chassis Module.
- The first acceptance milestone is the graph and frozen Workload vertical slice. Subsequent cleanup may
  delete obsolete scheduling-composition tests once equivalent public-behavior tests are in place.
