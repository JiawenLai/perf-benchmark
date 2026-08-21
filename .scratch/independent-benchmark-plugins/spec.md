# Independent Benchmark Plugins

Status: ready-for-agent
Triage: ready-for-agent

## Problem Statement

`perf-benchmark` 当前已经引入了面向独立 Plugin 的公开配置和 Catalog，但运行时仍保留
旧的 Slot/Plugin 组合方式：一个 workload 需要同时绑定 controller、arrival、admission、
ready-selection、think-time、context、error 等多个内部类别；一个 protocol 需要额外绑定
request middleware、response observer 和诊断组件。

这会让用户把一个完整功能误解成多个插件，也导致插件之间出现隐式配合关系。插件无法以
一个独立能力被安装、配置、验证和审计；同一功能的配置、生命周期和失败语义被分散在多
个 Slot 中，运行 provenance 还容易记录实现碎片而不是用户实际选择的能力。

用户需要一种“固定 Benchmark Chassis + 选择性 Plugin”的模型：适合插件化的完整用户能力
才是 Plugin；底盘语义、内部 Policy 和内部 Component 保持固定或私有。一个 Plugin 应该
拥有一个用户能力、一个配置根、一个生命周期和一个失败命运，并且不需要用户再选择另一个
具体 Plugin 才能运行。

## Solution

建立独立 Plugin 组合模型，并把它作为唯一公开的配置和 provenance 语义：

- `Benchmark Chassis` 固定 Run/Trial/Session/Attempt 生命周期、Selection/Allocation
  不变量、LoadEngine 调度和取消、资源边界、权威 Fact Store、Result Projection、传输
  运行时和 Run provenance。
- `Plugin Catalog` 在进程启动时通过 Python entry point 发现 Plugin Package，校验静态
  Manifest，随后冻结；新增或修改 Plugin 需要重启服务。
- `Plugin Activation` 是一次显式使用。每个 Activation 有唯一用户命名的 `name`、规范
  `plugin` 身份、版本、scope、criticality 和一个 Plugin-owned strict config。
- `Typed Host Contract` 是 Chassis 所有、带版本的 Host 接口。Plugin 只能提供已经登记
  的 Contract，不能通过 Contract 名称发明任意接口，也不能依赖另一个具体 Plugin。
- `Contract Slot` 只表示 Host-owned 的 provider cardinality 和调用规则，不再表示 Plugin
  类别。exclusive Contract 必须恰好一个显式 provider；multi-provider Contract 保留
  Activation 顺序。
- `Benchmark Definition` 包含底盘配置和显式的 run/execution Activations；`Host Definition`
  单独承载长驻 Host 的 host Activations。Activation 不得直接引用另一个 Activation。
- Plugin 的默认值只来自 Plugin-owned schema，归一化后的值冻结到 Run provenance；Host 不
  再维护一套 Plugin-specific 默认表。

公开的完整能力边界如下：

- Workload Plugin：完整拥有一种负载模型，以及其私有 arrival、admission、ready selection、
  think time、context、retry、error 和 warmup 语义。
- Protocol Plugin：完整拥有一种 wire API，包括 endpoint、认证、headers、timeout、编码、
  流解析、错误分类和标准时序提取。
- Dataset Plugin：完整拥有一种数据格式族或生成能力，包括 source、decode、Profile、
  normalization 和 rejection diagnostics。
- Selection Plugin：完整拥有 eligibility、ordering、quota 和 randomness 策略。
- Telemetry、Analyzer、Exporter、Reporter、Result Sink：按各自独立的生命周期和失败命运
  作为可选 Plugin。

内部 Policy、Middleware、Observer、Transport Runtime 和 Authoritative Fact Store 不再作为
公开 Plugin Activation。它们可以继续存在于 Chassis 或某个 Plugin 内部，但不得被用户单独
选择、发现或绑定。

## User Stories

1. As a benchmark operator, I want one workload capability to be configured as one Activation, so that I do not need to understand private scheduling policies.
2. As a benchmark operator, I want one protocol capability to be configured as one Activation, so that headers, timeout, stream parsing, and error classification cannot drift apart.
3. As a benchmark operator, I want one dataset capability to own source loading and normalization, so that a dataset does not require a chain of concrete plugins.
4. As a benchmark operator, I want Activation names to be user-chosen and unique only within one Definition, so that names describe local intent instead of framework roles.
5. As a benchmark operator, I want to activate the same installed Plugin more than once, so that one Run can use separate configurations without shared mutable state.
6. As a configuration author, I want every Plugin config to have one strict root, so that unknown fields and malformed values fail before preparation or network I/O.
7. As a configuration author, I want Plugin defaults to be normalized by the Plugin schema, so that the effective value is explicit and reproducible.
8. As a configuration author, I want `--set` to override only an already declared Activation, so that overrides cannot silently select or create a Plugin.
9. As a configuration author, I want missing exclusive Contracts to fail explicitly, so that the Host never invents a provider.
10. As a configuration author, I want multi-provider Contracts to preserve Definition order, so that delivery and observation order is deterministic.
11. As a Plugin author, I want to register one canonical Plugin Package identity at startup, so that installation and versioning are unambiguous.
12. As a Plugin author, I want to depend on Chassis-owned Contracts and ordinary libraries, so that my Plugin does not import or resolve another concrete Plugin.
13. As a Plugin author, I want my Plugin to own its configuration, lifecycle, and failure fate, so that it can be developed and tested independently.
14. As a Plugin author, I want the Host to expose typed domain and artifact Contracts, so that cross-capability data does not require Activation references.
15. As a Plugin author, I want a Plugin Manifest to describe identity, version, scope, provided Contracts, and schema, so that the Catalog can validate it before use.
16. As a Plugin author, I want the Catalog to reject unknown Contract names, so that arbitrary string-based integration does not leak into the platform.
17. As a Host maintainer, I want Catalog discovery to occur only at process start, so that a running Host has a stable installed set.
18. As a Host maintainer, I want code changes to take effect after restart, so that hot reload cannot mutate a running Run.
19. As a Host maintainer, I want no transitive Activation, fallback provider, migration layer, or compatibility conversion, so that the composition graph remains explicit.
20. As a Host maintainer, I want Host Definition and Benchmark Definition to remain separate, so that long-lived Host capabilities are not repeated in every Run.
21. As a benchmark operator, I want a Run Snapshot to capture the complete Plugin Set, so that a Run can be audited without consulting the current Catalog.
22. As a benchmark operator, I want Contract Bindings frozen with the Run Snapshot, so that provider order and cardinality remain stable for every Trial.
23. As a benchmark operator, I want normalized Plugin config included in provenance, so that defaulted values are visible in reproducibility records.
24. As a benchmark operator, I want a running Run to remain unchanged when another Plugin is installed or configured, so that results are comparable.
25. As a benchmark operator, I want Plugin failure to follow Activation criticality, so that required failures terminate their owning scope and optional failures remain diagnosable without fallback.
26. As a benchmark operator, I want a failed optional Plugin to be unable to satisfy a required Contract, so that partial capability does not produce misleading results.
27. As a benchmark operator, I want Workload Plugin decisions to remain inside the Chassis scheduling contract, so that Permit, Session, Attempt, and terminal semantics stay comparable.
28. As a benchmark operator, I want Protocol Plugin timing events to use Chassis-owned event semantics, so that protocol implementations cannot redefine benchmark facts.
29. As a benchmark operator, I want Dataset Plugin rejection diagnostics to be explicit, so that unsupported records are not silently dropped.
30. As a benchmark operator, I want Selection Plugin output to preserve complete Execution Sequence atomicity, so that a Session is not truncated by a private selector.
31. As a benchmark operator, I want Telemetry failure isolated from Protocol failure, so that optional observation does not change target execution semantics.
32. As a result consumer, I want Analyzer, Exporter, Reporter, and Result Sink Plugins to read committed Facts or Projections, so that they cannot mutate authoritative Run facts.
33. As a result consumer, I want Result Sink failure isolated from a completed Run, so that delivery retry does not re-run measured execution.
34. As a security-conscious operator, I want secrets to remain runtime-only, so that Plugin configuration and provenance do not persist API keys or external credentials.
35. As a security-conscious operator, I want the platform to avoid a Plugin permission subsystem, so that scope is not confused with sandboxing or an unimplemented security promise.
36. As a maintainer, I want internal Policies and Components to remain testable without becoming public Plugins, so that implementation modularity does not create configuration complexity.
37. As a maintainer, I want the old multi-Slot scheduling graph removed after migration, so that there is one source of authority for workload composition.
38. As a maintainer, I want protocol middleware and observer bindings removed from the public graph, so that Protocol is a complete capability boundary.
39. As a maintainer, I want the Transport Runtime to remain Chassis infrastructure, so that Protocol does not depend on a second concrete Runtime Plugin.
40. As a CLI user, I want `run` to accept a Benchmark Definition rather than legacy top-level Plugin-shaped tables, so that configuration vocabulary matches runtime composition.
41. As a Web user, I want Web-created Runs and headless Runs to compile the same Definition, so that presentation does not change benchmark semantics.
42. As an auditor, I want CLI/Web failures for invalid Activation config to happen before Dataset preparation or target I/O, so that errors are cheap and safe.
43. As a test author, I want the highest acceptance test to cross Definition compilation, Run Snapshot, deterministic execution, SQLite Facts, provenance, and CLI/Web result behavior, so that the public architecture is tested end to end.
44. As a test author, I want focused tests at `compile_definition`, so that Catalog discovery, schema validation, cardinality, activation naming, and no-I/O failure are covered.
45. As a test author, I want focused tests at `LoadEngine.run_trial(...)`, so that workload/protocol Plugin behavior is tested through the existing runtime seam rather than private collections.
46. As a release maintainer, I want all non-E2E regression, Ruff, code-size, import-boundary, and documentation gates to remain green, so that the refactor does not trade architecture for instability.
47. As a release maintainer, I want Docker E2E to remain an environment-dependent qualification, so that unavailable Docker infrastructure is reported separately from code failures.

## Implementation Decisions

- The public composition model is `Benchmark Definition → Plugin Catalog → Plugin Activations →
  Contract Bindings → Run Snapshot`.
- The existing `Benchmark Chassis` remains the authority for lifecycle, allocation, scheduling,
  facts, projections, resource bounds, and transport execution.
- Plugin identity is canonical and versioned. One installed distribution registers exactly one Plugin
  through the startup discovery group. A source repository may contain multiple distributions, but a
  distribution must not register a family of unrelated Plugin identities.
- Plugin scopes are `host`, `run`, and `execution`. Trial is not a Plugin scope.
- Activation identity consists of `name`, `plugin`, version, scope, normalized config, criticality,
  and provided Contracts. Activation names are not Contract role names.
- The Catalog freezes before Activation. Activation validates the descriptor's strict schema and
  stores a deeply immutable normalized configuration.
- Contract names and versions are registered by the Chassis. A descriptor that provides an unknown
  Contract is rejected during Catalog registration.
- Contract cardinality is validated before preparation. No provider is selected by installation order,
  name convention, fallback, inferred preference, or transitive dependency.
- `Benchmark Definition` must provide exactly one Dataset, Workload, and Protocol provider. Selection,
  Telemetry, Analyzer, Exporter, Reporter, and Result Sink providers are optional according to their
  Contract cardinality.
- A Host Definition is a separate process-level input for host-scoped Activations. A Benchmark
  Definition cannot repeat or override Host Activations.
- Plugin config defaults belong only to Plugin schemas. The Chassis may own cross-plugin benchmark
  invariants, but must not duplicate Plugin-specific fields or default tables.
- `Plugin Set` and `Contract Bindings` are primary Run provenance. The internal execution graph may
  exist during migration, but it is not a user-visible Plugin model and must not be the long-term
  authority for public composition.
- Workload Plugin implementations absorb the current private scheduling policies. Arrival, admission,
  ready selection, think time, context, retry, error, and warmup remain private components of the
  Workload Plugin.
- Protocol Plugin implementations absorb request headers, timeout handling, response observation,
  stream decoding, error classification, and timing extraction. Those pieces are not independent
  public Activation categories.
- Dataset Plugin implementations absorb source acquisition, decoding, Profile validation,
  normalization, generation, and rejection diagnostics behind the Canonical Dataset Contract.
- Selection remains one complete Selection Plugin. Internal ordering and quota helpers are not
  individually discoverable.
- Telemetry is independent from Protocol and cannot redefine authoritative benchmark Facts.
- Analyzer, Exporter, Reporter, and Result Sink operate after Fact commit or Projection publication;
  they cannot own or rewrite the Authoritative Fact Store.
- There is no hot install, hot reload, hot unload, external Plugin process runtime, permission system,
  Plugin dependency resolver, compatibility layer, migration path, or implicit fallback.
- Legacy top-level `target`, `dataset`, `trials`, `warmup`, and `results` configuration is removed,
  not translated. Existing internal tests and fixtures must use the new Definition or private Chassis
  constructors as appropriate.
- The highest external acceptance seam is one deterministic local Run that starts at Definition
  compilation and ends with persisted Facts, Plugin provenance, Projection/result behavior, and CLI/Web
  status. The focused seams are `compile_definition` and `LoadEngine.run_trial(...)`.
- The implementation must reuse the existing `WorkloadPreparer`, `WorkloadFeed`, `LoadEngine`,
  `PersistedFactIngestion`, Result Projection, and Web/headless service seams rather than creating a
  parallel execution coordinator.

## Testing Decisions

- Tests assert external behavior, immutable identity, error timing, persisted Facts, provenance,
  cardinality, ordering, and result behavior. They do not inspect private policy collections, task
  handles, registry internals, or legacy tuple-index implementation details.
- Definition compilation tests cover arbitrary Activation names, duplicate names, unknown Plugins,
  unknown Contracts, strict extra-field rejection, default normalization, Path resolution, secret
  rejection, missing providers, too many exclusive providers, multi-provider order, and no-I/O
  failure.
- Catalog tests cover startup entry-point discovery, duplicate Plugin identities, frozen catalog
  mutation rejection, descriptor Manifest shape, schema validation, and independent repeated
  Activations.
- Run Snapshot tests cover immutable Plugin Set/Contract Binding provenance, normalized defaults,
  deterministic identity hashes, post-freeze source mutation, and separation from runtime secrets.
- The highest acceptance test uses a deterministic local HTTP adapter and a small local dataset. It
  asserts the Definition compiles, the Run starts without network discovery beyond the local target,
  requests are emitted, SQLite Facts complete, provenance contains the declared Plugin Set and Contract
  Bindings, and CLI/Web return the same result semantics.
- Workload Plugin tests cover fixed-concurrency, request-rate, historical replay, fixed-active-sessions,
  and session-request-rate through the existing scheduling/runtime seam. They verify that private
  Policies preserve Permit, Session, Attempt, cancellation, drain, retry, and terminal semantics.
- Protocol Plugin tests cover request construction, authentication injection, timeout, streaming and
  non-streaming decode, error classification, first-output timing, media capability validation, and
  secret redaction without exposing middleware/observer as public Plugins.
- Dataset Plugin tests cover local and hub resource identity, generation, Profile normalization,
  tokenizer settings, rejection diagnostics, bounded preparation, and Canonical Dataset output.
- Selection Plugin tests cover complete-sequence atomicity, ordering, quota, randomness, allocation
  identity, and reproducibility from the single Global Seed.
- Execution Plugin tests cover Reporter/Exporter/Result Sink isolation from committed Facts,
  deterministic Activation order, optional failure diagnostics, and retryable delivery behavior.
- Regression gates include all non-E2E tests, Ruff, compile checks, code-size/import-boundary tests,
  documentation tests, and `git diff --check`. Docker E2E is run when a Docker daemon is available;
  an unavailable daemon is reported as an environment limitation, not converted into a code result.
- Existing component-freeze, runtime-graph handoff, protocol request assembly, unified scheduling,
  run provenance, configuration, Web dashboard, and code-size tests are prior art. They should be
  migrated toward the public seams and obsolete Slot assertions removed as the old graph disappears.

## Out of Scope

- Making every internal module a Plugin.
- Introducing a general Plugin dependency graph, service locator, dynamic injection, or Cordis-style
  everything-is-a-plugin runtime.
- Hot installation, reload, unload, live migration, compatibility adapters, or fallback providers.
- A Plugin permission/sandbox system, external Plugin process protocol, or arbitrary remote code loading.
- Changing the semantic meaning of Run, Trial, Session, Logical Request, Attempt, Permit, Facts,
  projections, metrics, formulas, or result schema.
- Replacing the Transport Runtime or Authoritative Fact Store with selectable Plugins.
- Adding new workload modes, protocol families, dataset formats, analyzers, exporters, or UI features
  unrelated to the boundary refactor.
- Preserving legacy YAML or direct CLI field configuration through a migration or compatibility layer.
- Rewriting the Web UI or introducing a second Run service.
- Treating private Policy unit tests as evidence that a public Plugin boundary is correct.

## Further Notes

- The accepted architecture decision is recorded in the domain ADR for composing independent
  benchmark Plugins. This spec supersedes earlier drafts that described separate Runtime, Policy,
  Middleware, Observer, Profile, or Decoder Plugin categories as user-facing composition units.
- The current code already contains a forward-only Definition/Catalog/provenance slice. The remaining
  work is to make the public Plugin Set the sole composition authority and then delete the old internal
  multi-Slot Plugin graph rather than maintaining two models.
- The user explicitly prefers direct refactoring over compatibility preservation. Obsolete names and
  paths should be deleted once their callers have moved.
- Recommended implementation order is: freeze public Catalog/Definition authority; migrate one
  fixed-concurrency + OpenAI Chat vertical slice; migrate other Workload and Protocol variants;
  migrate Dataset and Selection; migrate execution Plugins; remove old graph categories; finish with
  provenance, documentation, and full qualification.
