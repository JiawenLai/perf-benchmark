# Benchmark Platform Plugin Architecture Specification

Status: ready-for-agent
Triage: ready-for-agent

## Problem Statement

作为性能测试工具的使用者和维护者，我希望 `perf-benchmark` 能从当前主要解决
Load Execution 的工具，演进成一个可长期运行、可追溯、可比较、可扩展的基准测试平台。

当前代码已经具备若干重要底盘能力：统一的 `LoadEngine` 执行生命周期、有界的
Prepared Dataset/Workload Feed、冻结的 `ComponentGraph`、canonical SQLite 事实库、
版本化 `Result Projection`、Reporter/Exporter/Result Sink，以及明确的
`Run / Trial / Logical Request / Attempt / Session` 领域模型。但数据集来源、协议、
Runtime、统计分析、结果展示、硬件监控和 Web 控制面仍然主要以 Python 进程内实现，
新增厂商接口或分析能力容易穿越多个层次。

用户需要同时支持：

- 兼容已有和未来大量数据集格式，而不是把 top10 当成固定上限；
- 兼容多家厂商的文本、多模态、音频和视频接口，并允许用户自定义协议插件；
- 从已有数据集分析分布并随机生成新的数据集；
- 统计 session、system prompt、首轮长度、轮次增长、聚类和分布；
- 基线对比、结果分析、瓶颈定位和硬件/CUDA profiler 关联；
- `perf-benchmark-web-app` 长驻控制面和 `perf-benchmark-headless` 一次性执行；
- `npx` 一行启动 Web 页面；
- 新插件可以安装、配置并用于新的 Run，而已运行 Run 的执行图不能改变；
- TypeScript、Python 和 Go 可以各自承担适合的职责，而不共享进程内对象。

如果把“Everything is a Plugin”机械地应用到每一个模块，会破坏核心实验语义、事实一致性、
可复现性和结果可比性；如果完全不插件化，又无法形成扩展生态。因此需要明确哪些能力
应当保持为稳定底盘，哪些能力应当通过 slot/port 插件扩展。

## Solution

建立“固定实验底盘 + 选择性插件化”的平台架构。

核心底盘负责所有必须在不同实现之间保持一致的语义：领域模型、Run/Trial 生命周期、
Workload View、Selection/Allocation 不变量、Load Execution Coordinator、事实 envelope、
事件顺序、资源调度、持久化完整性和 Projection 生命周期。可替换且需要独立演进的能力
通过强类型 slot/port 接入，包括 Dataset Profile/Source/Decoder、Protocol Adapter、
Runtime Adapter、调度策略、Result Analyzer、Exporter、Presenter、Telemetry 和 Profiler。

一个 `Run` 在启动前完成 Profile 解析、插件选择、能力校验、配置校验和 `ComponentGraph`
冻结。Run 内所有 Trial 共用冻结后的插件图、配置摘要、契约和运行时身份。插件可以在
控制面中被安装、启用、停用或升级，但这些变化只影响未来新建的 Run，不影响已有 Run。

Web 和 headless 都复用同一 Run service 和执行底盘。Web 只提供长驻控制面和观察能力，
每个 Run 使用独立 worker；headless 负责装配、执行、导出后退出。在线结果和最终结果
来自同一条 append-only Fact Stream：事实先可靠持久化，再增量更新 Online Projection；
Run 完成后用同一批事实 replay 得到 Final Projection，二者必须收敛。

### Architecture shape

```text
CLI (web | headless | run)
  -> Plugin Host / Profile Resolver
  -> frozen Run ComponentGraph
  -> prepared Canonical Dataset + Workload View
  -> fixed Load Execution Coordinator
       + Runtime Adapter Plugin (Go/Python/other)
       + Protocol Adapter Plugin
       + Policy Plugins
  -> Fact WAL / Persisted Run Facts / SQLite FactStore
  -> Online Projection and replayable Result Projection
  -> Analyzer / Exporter / Presenter / Telemetry Plugins
```

## User Stories

1. As a benchmark operator, I want to start a Web control plane with one command, so that I can create and observe Runs without assembling services manually.
2. As a CI operator, I want a one-shot headless command, so that the same benchmark semantics can run in automation and exit with a meaningful status.
3. As a benchmark operator, I want Web and headless to use the same Run service, so that results do not depend on the presentation surface.
4. As a benchmark operator, I want each Run to execute in an independent worker, so that browser/API work does not contaminate measured Load Execution behavior.
5. As a benchmark operator, I want multiple Runs to be queued or executed concurrently under resource limits, so that a long-running Web control plane can manage a test campaign.
6. As a benchmark operator, I want a Run to freeze its ComponentGraph before any target request, so that all Trials in the Run are comparable.
7. As a benchmark operator, I want installing or upgrading a plugin to affect only future Runs, so that an active Run cannot change underneath me.
8. As a benchmark operator, I want a failed worker to invalidate the current Trial without resuming it, so that interrupted measurements are not incorrectly stitched together.
9. As a plugin author, I want a manifest to describe plugin identity, runtime, capabilities, contracts, configuration schema, and permissions, so that the Host can discover and validate it.
10. As a plugin author, I want to depend on stable ports and contracts rather than concrete plugins, so that my plugin can be installed independently.
11. As a plugin author, I want to provide a new capability without modifying the core, so that the platform can grow without a central switch statement.
12. As a platform maintainer, I want to keep Run/Trial state semantics in the core, so that every Runtime Adapter produces comparable lifecycle facts.
13. As a platform maintainer, I want resource scheduling in the control-plane core, so that workers cannot silently compete for the same GPU, port, or target quota.
14. As a configuration user, I want a Profile to declare plugin selection and binding explicitly, so that no hidden fallback changes the experiment.
15. As a configuration user, I want invalid plugin configuration to fail before preparation or network I/O, so that configuration errors are cheap and clear.
16. As a configuration user, I want a Run Snapshot to capture normalized configuration and plugin identities, so that an old Run is self-describing.
17. As a data user, I want to load local files, directories, remote sources, Hugging Face, and ModelScope through Dataset Source plugins, so that source transport is independent from dataset semantics.
18. As a data user, I want unlimited custom Dataset Decoder/Profile plugins, so that the initial top10 format roster does not constrain future adoption.
19. As a dataset author, I want source-specific mapping to stay in a typed Dataset Profile, so that the engine never learns raw source fields.
20. As a dataset user, I want the existing Canonical Dataset and Workload View semantics to remain stable, so that custom formats still produce comparable Requests and Sessions.
21. As a dataset user, I want to analyze an existing dataset before generation, so that generated workloads preserve observed distributions.
22. As a dataset user, I want to generate workloads from explicit distributions, so that I can test controlled input/session/token-length scenarios.
23. As a reproducibility auditor, I want one Global Seed with labeled derived streams, so that random generation and selection are deterministic without shared mutable RNG state.
24. As a multimodal workload user, I want canonical content parts for text, image, audio, video, and tools, so that protocol plugins can map them to provider-specific wire formats.
25. As a dataset user, I want unsupported media or session structures to fail during preparation/capability validation, so that the engine does not silently drop data.
26. As a protocol author, I want to support OpenAI-compatible and other vendor APIs through Protocol Adapter plugins, so that transport and wire encoding remain outside the core scheduler.
27. As a protocol author, I want to declare supported models, modalities, streaming events, authentication, and request controls, so that capability negotiation is explicit.
28. As a benchmark operator, I want capability mismatch to fail before target I/O, so that an incompatible workload cannot produce misleading partial results.
29. As a runtime author, I want to implement a Go high-concurrency Runtime Adapter, so that request execution can scale without putting Python data dependencies on the hot path.
30. As a data/analysis author, I want Python Runtime Adapter plugins for Hugging Face, ModelScope, Transformers, and statistical processing, so that Python remains available where its ecosystem is strongest.
31. As a runtime author, I want cross-language plugins to communicate through a versioned typed protocol, so that Python, Go, and TypeScript do not share process objects.
32. As a policy author, I want arrival, admission, ready selection, think-time, context, retry, and error classification policies to be plugins, so that workload behavior can evolve without duplicating the coordinator.
33. As a platform maintainer, I want policy plugins to return only closed typed decisions, so that they cannot redefine Permit, Session, Attempt, or terminal-state semantics.
34. As a benchmark operator, I want core Facts to have stable IDs, timestamps, ordering, and terminal completeness rules, so that results from different plugins remain comparable.
35. As a storage author, I want to implement FactStore and ArtifactStore plugins behind stable ports, so that storage deployment can evolve without changing execution semantics.
36. As a privacy-conscious operator, I want prompt, response, media, and credentials excluded from Persisted Run Facts by default, so that normal benchmarking does not leak sensitive payloads.
37. As a debugging operator, I want an explicit redaction/encrypted ArtifactStore plugin, so that payload capture is opt-in and auditable.
38. As a reliability engineer, I want core result facts to be delivered at least once and deduplicated by event ID, so that Facts cannot be silently lost.
39. As a reliability engineer, I want telemetry sampling loss to be explicit and counted, so that best-effort observations are not mistaken for complete evidence.
40. As a metrics author, I want Result Projection plugins to derive metrics from immutable facts, so that formulas are replayable and independently versioned.
41. As a metrics consumer, I want online and final projection to use the same fact stream and implementation semantics, so that final values converge rather than disagree.
42. As a benchmark operator, I want baseline comparison to validate environment, workload, protocol, engine, and formula comparability, so that regression verdicts are trustworthy.
43. As an analysis author, I want clustering, anomaly detection, bottleneck analysis, and quality decisions to be Result Analyzer plugins, so that analysis can expand without changing raw facts.
44. As an analysis consumer, I want every bottleneck finding to cite metrics, facts, traces, time windows, and confidence, so that conclusions are evidence-backed.
45. As an exporter author, I want HTML, CSV, XLSX, JSON, and remote delivery to be exporter/sink plugins, so that reporting does not leak into execution.
46. As a UI author, I want pages, routes, panels, charts, table columns, and commands to be UI plugins, so that the Web surface can grow without a monolithic SPA.
47. As a Web operator, I want installed UI packages discovered through manifests, so that new UI capabilities can be configured for future Runs without arbitrary remote script execution.
48. As a TUI user, I want the same Host API and Presenter contracts as Web, so that terminal and browser views agree on task state.
49. As an observability operator, I want Prometheus, OTLP, Grafana, Nsight Systems, Nsight Compute, and CUDA operator tracing as telemetry/profiler plugins, so that monitoring is optional and replaceable.
50. As a performance auditor, I want telemetry and profiler work isolated from the request timing path, so that measurement overhead is visible and bounded.
51. As a deployment operator, I want manifests to record package source, version, content digest, runtime, and permissions, so that a Run can be reproduced and audited.
52. As a security operator, I want plugins loaded only from an installed/allowlisted catalog, so that a Profile cannot execute arbitrary network URLs.
53. As a maintainer, I want plugin contracts to evolve additively, so that frequent breaking changes reveal a bad boundary instead of creating compatibility layers.
54. As a maintainer, I want a contract mismatch to fail explicitly, so that the system never silently adapts or drops semantics.
55. As a benchmark operator, I want incomplete Trials retained as audit evidence but excluded from formal conclusions, so that failures remain inspectable without contaminating baselines.
56. As a test author, I want the main acceptance test to cross Profile, frozen ComponentGraph, Load Execution, persisted Facts, replayed Projection, and Web/headless adapters, so that the architecture is validated end to end.
57. As a maintainer, I want existing deep modules such as `WorkloadPreparer`, `WorkloadFeed`, `LoadEngine.run_trial`, `PersistedFactIngestion`, and `TrialProjection` reused, so that the plugin architecture deepens existing seams instead of creating parallel orchestration.
58. As a release maintainer, I want official default capabilities shipped as ordinary plugins and profile templates, so that the core does not accumulate hidden fallback implementations.

## Implementation Decisions

### Core versus Plugin boundary

The following remain fixed core behavior because changing them would change the meaning of an experiment:

- `Run`, `Trial`, `Sweep Point`, `Logical Request`, `Attempt`, `Session`, Permit, and terminal-state semantics.
- Canonical Dataset, `request`/`session` Workload View, Session Membership, authoritative Turn order,
  Sequence Selection Atomicity, Selection/Allocation invariants, and bounded Workload Feed.
- `Load Execution Coordinator` and its clock, queue, timer, cancellation, drain, Attempt lifecycle,
  Session lifecycle, and fact ordering.
- Fact envelope, stable event IDs, ordering keys, durability/completeness semantics, redaction defaults,
  and the canonical SQLite fact model required by the current repository.
- Result Projection lifecycle (`init`, `apply`, `snapshot`, `finalize`, `replay`) and atomic publication rules.
- Cross-Run Resource Scheduler and worker supervision.
- Cross-language IDL/transport primitives and Host API contracts.

The following are extension points:

- Dataset Source, Decoder, Profile, Normalizer, Analyzer, and Generator.
- Protocol Adapter, request encoding, response decoding, and transport-specific capability declarations.
- Runtime Adapter implementations, including Go and Python processes.
- Arrival, admission, ready selection, think-time, context, retry, and error-classification policies.
- FactStore, ArtifactStore, Telemetry Collector/Sink, Profiler Adapter.
- Result Projection implementations, Result Analyzer, Baseline Analyzer, Exporter, Result Sink,
  Reporter, Web Presenter, TUI Presenter, and UI route/panel/chart/command extensions.

Plugins do not redefine core semantics. Policy plugins return typed decisions and the Coordinator validates
them. Protocol plugins own wire compatibility but do not change Canonical Workload View semantics.
Projection plugins own formulae but read immutable facts and declare formula identity and applicability.

### Plugin manifest, Profile, and Run Snapshot

The plugin manifest is package metadata and capability declaration. It contains a stable `pluginId`, plugin
version, runtime kind, entrypoint/process command, provided slot/capability contracts, required contracts,
configuration schema, UI entrypoints where applicable, and permissions. It does not activate a plugin.

Dataset Compatibility Profiles remain typed, code-defined `ProfileDefinition` objects published through the
existing project decision in ADR-0017; a generic YAML manifest does not replace or duplicate ProfileDefinition.
The broader plugin manifest describes package capabilities, while a Profile selects and configures plugins.

Profile is declarative. It selects installed plugins, binds them to slots, supplies strict configuration,
and declares Run-level workload/target/trial controls. It cannot execute arbitrary code, call plugin internals,
or provide implicit fallback.

Run creation resolves Profile, validates configuration/capability/cardinality, prepares the Canonical Dataset,
freezes Selection/Allocation and dependencies, and writes a Run Snapshot containing plugin IDs, versions,
content digests, contract identities, normalized configuration, order, criticality, graph hash, resource
requirements, data/protocol fingerprints, and formula identities. The Snapshot is immutable for the Run.

### Plugin loading and lifecycle

The Plugin Host/Loader is the minimum bootstrap kernel. It discovers only installed/allowlisted packages,
validates manifests, registers ports and slot implementations, resolves declared contract requirements, and
freezes the graph before execution. It does not discover arbitrary URLs or scan an uncontrolled environment.

TypeScript control-plane and UI plugins may run in the trusted Host process. Python and Go plugins run as
independent processes through the same typed command/event protocol; they do not share in-process objects.
All plugins expose the same conceptual lifecycle: install/register, configure, start, stop, and dispose.
Control-plane plugin installation/reload is allowed when it cannot mutate an existing Run Snapshot. Execution,
Facts, Projection, and Runtime Adapter bindings of an active Run cannot be replaced.

### Execution and language responsibilities

The fixed Load Execution Coordinator owns scheduling semantics and invokes a selected Runtime Adapter through
its stable port. The official high-concurrency Runtime Adapter is Go. Python plugins handle dataset and analysis
ecosystem integrations and may provide alternative Runtime Adapters, but they do not change Coordinator semantics.
TypeScript owns CLI, Host API, Web control plane, task orchestration, and UI Host.

Web and headless use the same Run service and ComponentGraph. Web starts/monitors an independent worker per Run;
headless assembles, executes, reports, and exits. A worker crash invalidates the current Trial, preserves partial
Facts, and never resumes the same Trial by concatenating two execution windows.

### Dataset and protocol boundaries

Dataset-specific source mapping belongs to typed Dataset Profiles and related Dataset plugins. Canonical Dataset,
Canonical Request Record, Workload View, Session Membership, and Turn order remain core contracts. The platform
supports arbitrary custom decoders/profiles; the initial top10 formats are only an initial official roster.

Protocol plugins consume canonical content parts such as text, image, audio, video, and tool calls and produce
provider-specific requests/response events. They declare capabilities for modalities, streaming, authentication,
models, and controls. Static incompatibility fails during Run assembly; record-specific wire incompatibility fails
at the Protocol boundary immediately before transmission, in accordance with ADR-0028.

### Facts, storage, projection, and analysis

Core result facts are append-only, at-least-once, deduplicable, and persisted through the current canonical SQLite
fact model. FactStore and ArtifactStore are replaceable ports only where the replacement preserves the required
fact semantics; the core does not permit disabling mandatory result facts or redefining their meaning.

Prompt, response bodies, media, credentials, and private tokenizer contents are excluded by default. Explicit
ArtifactStore/RedactionPolicy plugins may capture protected payloads with access controls, encryption, retention,
provenance, and content references.

Online Projection consumes facts only after durable acceptance. Final Projection replays the same persisted facts;
online final snapshots and replay output must converge. Result Analyzer plugins consume completed projections and
facts for baseline comparison, quality, clustering, anomaly detection, and bottleneck findings. Findings cite
their evidence and do not rewrite raw facts.

### Web, TUI, export, telemetry, and profiler

Host API is transport-independent and typed. HTTP commands/queries and SSE subscriptions are the initial carrier;
other carriers may be added without changing the business API. UI plugins are installed packages discovered through
manifests and may contribute routes, panels, charts, table columns, and commands. The browser does not load arbitrary
remote URLs in the initial implementation.

Reporter, Exporter, Result Sink, Telemetry Collector/Sink, Profiler Adapter, Web Presenter, and TUI Presenter are
separate extension points. Prometheus/Grafana and Nsight/NCU integrations are optional plugins. Telemetry and
profiling run in a sidecar, independent process, or bounded observer path and record their own overhead/provenance.

### Resource scheduling and recovery

Resource Scheduler is core control-plane infrastructure. It manages Run queueing, worker creation, CPU/GPU/port/
target quotas, cancellation, and release. Plugins declare resource requirements but do not allocate resources across
Runs. Multiple Runs may execute concurrently when resources permit, each with separate worker, WAL, Facts, Projection,
and provenance namespace.

## Testing Decisions

- The primary acceptance seam is the canonical Run path: Profile → frozen ComponentGraph/Run Snapshot →
  Load Execution Coordinator → Persisted Run Facts → Online Projection → replayed Result Projection → Web/headless adapter.
- Existing deep seams remain the implementation test surfaces: `build_component_graph`, `WorkloadPreparer`,
  `WorkloadFeed`, `LoadEngine.run_trial`, `TrialPhaseExecutor.execute`, `PersistedFactIngestion`,
  `TrialProjection.project`, canonical SQLite query/post-process services, and Host API adapters.
- Tests assert observable behavior, published artifacts, persisted facts, error stage/code, graph identity,
  resource bounds, terminal completeness, and projection convergence. They do not assert private collections,
  helper call counts, package paths, or concrete SQL layout unless the schema contract requires it.
- ComponentGraph tests cover Profile binding, slot cardinality, capability negotiation, deep freeze, graph hash,
  manifest/provenance capture, and rejection of Runtime/Plugin replacement during an active Run.
- Cross-language contract tests use fake Go/Python process adapters and typed envelopes to verify commands,
  events, cancellation, health, retry, and at-least-once deduplication without requiring real model services.
- Dataset tests cover custom Profile/Decoder combinations, canonical Workload View invariants, bounded preparation,
  deterministic Global Seed derivation, analysis-to-generation freezing, multimodal content preservation, and
  protocol-independent prepared artifacts.
- Runtime/policy tests prove that policy plugins return only valid typed commands and cannot mutate Coordinator
  state, timers, queues, Session maps, or facts directly.
- Protocol tests cover static capability preflight before target I/O and record-specific wire failure immediately
  before transmission, preserving the existing Protocol boundary decision.
- Facts/Projection tests cover WAL recovery, event ID deduplication, durable-before-online publication,
  online/replay convergence, incomplete Trial exclusion, immutable raw facts, and versioned formula identity.
- Web/headless tests prove both surfaces invoke the same Run service, browser/API activity is outside the worker,
  SSE subscriptions observe persisted events, and worker crashes invalidate rather than resume a Trial.
- Resource tests cover concurrent Run isolation, GPU/port/target quota enforcement, bounded queues, cancellation,
  worker cleanup, and telemetry/profiler isolation from measured request timing.
- UI/Presenter tests cover manifest discovery, installed-package roster, route/panel registration, typed Host API
  usage, and rejection of arbitrary remote script URLs.
- Privacy/security tests verify default payload exclusion, redaction, secret handling, artifact references,
  manifest permissions, allowlisted plugin catalog, and provenance completeness.
- Every implementation slice follows red-green-refactor and runs focused pytest, Ruff, compileall, import-boundary
  checks, and `git diff --check`. Final qualification runs the complete non-E2E suite and schema/documentation checks;
  Docker, real model, network, MySQL, and external profiler runs require separate authorization.

## Out of Scope

- Dynamic replacement of execution, Fact, Projection, Protocol, or Runtime plugins within an active Run.
- Resuming an interrupted Trial by concatenating pre-crash and post-crash execution.
- Making every internal class or every domain invariant a plugin.
- Plugin-to-plugin imports, concrete implementation dependencies, or an unrestricted generic Hook manager.
- Implicit fallback, migration layers, compatibility facades, or silent semantic conversion.
- Replacing the existing Canonical Dataset, Workload View, SQLite fact model, or domain terminology.
- Remote arbitrary JavaScript URLs or an untrusted browser code sandbox in the first implementation.
- Running arbitrary third-party code from a Profile without installation/catalog/allowlist controls.
- Adding a new dataset format, vendor protocol, metric formula, UI page, or profiler integration as part of this
  architecture spec; those are follow-up plugin implementation tickets.
- A distributed multi-node scheduler, cloud control plane, hosted plugin marketplace, or multi-tenant security model.
- Treating telemetry/profiler samples as authoritative result facts.
- Storing prompt, response body, media, credentials, or private tokenizer contents in normal Persisted Run Facts.
- Changing existing schema/metric/report semantics merely to fit the plugin architecture.
- Modifying Python dependencies, `uv.lock`, Docker base images, Helm defaults, or release layout in this spec.

## Further Notes

- This specification supersedes the conceptual plugin-boundary portions of earlier exploratory documents,
  while preserving existing domain glossary terms and accepted ADRs. In particular, Dataset Profile definitions
  remain code-defined and typed per ADR-0017, Protocol incompatibility remains at the Protocol seam per ADR-0028,
  and preparation continues to converge on the canonical record sink per ADR-0035.
- The existing `PluginRegistry`, `PluginBinding`, cardinality validation, and frozen `ComponentGraph` are
  implementation evidence and should be deepened rather than replaced by a second composition framework.
- Cordis and DeepSeek Harness are reference sources for lifecycle, Host/Client, bundle/profile composition,
  durable events, projections, and UI extension. Their dynamic runtime replacement and general-purpose agent
  semantics are not imported into the measurement-critical Coordinator.
- Official capabilities are shipped as ordinary installed plugins and profile templates. The core contains no
  hidden business fallback.
- The initial vertical slice should be the smallest end-to-end path: one built-in Dataset Profile, one Protocol
  Adapter, one Go Runtime Adapter boundary (a fake process is sufficient for contract tests), SQLite Facts,
  one official Projection, HTTP/SSE Host API, and both Web/headless entrypoints. Additional vendor, media,
  generator, analysis, exporter, and profiler plugins follow the same contracts.
- This parent spec is ready for `/to-tickets`. Tickets should be tracer-bullet slices with explicit blocking
  edges, and implementation should reuse current deep modules rather than create parallel orchestration.
