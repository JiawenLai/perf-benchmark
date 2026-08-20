# Unified Chassis Plugins, Request Cancellation, and API-key Selection

Status: ready-for-agent
Triage: ready-for-agent

## Problem Statement

`perf-benchmark` now contains three related capability changes: independent benchmark Plugins,
request-level response cancellation, and multi-API-key selection. They were developed and merged in
separate steps, so the public contract is not yet one coherent system.

The Plugin Catalog can discover and validate Plugin metadata, but the remaining runtime path still
contains the former multi-Slot graph, name-tail dispatch, non-executable built-in factories, and
fallbacks to legacy configuration. A user-visible capability is therefore split across implementation
fragments rather than owned by one Plugin. The official source layout also needs to be easy to navigate:
official code belongs directly under `perf_benchmark/plugins/{dataset,workload,protocol,selection,delivery}`;
there is no `official/` directory and no official-vs-third-party runtime distinction.

Cancellation must model a real target-service user cancelling one request. It must address exactly one
Attempt, support streaming chunk and non-streaming time triggers, begin timing at Transport Runtime
handoff, preserve partial facts, and interact correctly with completion, retry, warmup, and metrics.
The configuration must remain one bounded-distribution contract: no `mode`, `enabled`, or
`probability` field.

API-key selection must support one or many runtime credentials without putting secret values in a
Benchmark Definition, Run Snapshot, provenance, diagnostics, logs, or result database. Selection must
be deterministic and tied to the Logical Request rather than to an individual retry Attempt.

Without one specification, a merge can make one of these capabilities regress, introduce a silent
fallback, or produce facts that no longer match the stated benchmark semantics.

## Solution

Keep the Benchmark Chassis fixed and make only complete user capabilities independently selectable.
The Chassis owns lifecycle, allocation, scheduling, cancellation semantics, bounded Transport Runtime,
Authoritative Fact Store, Result Projection, resource limits, and provenance. Plugins own complete
capabilities behind versioned Typed Host Contracts.

The public composition is:

`Benchmark Definition -> Plugin Catalog -> explicit Activations -> Contract Bindings -> frozen Run Snapshot -> canonical Run`

Official Plugins are shipped in the Chassis distribution but use exactly the same identity, schema,
factory, lifecycle, failure, discovery, and conformance rules as third-party Plugins. Source grouping
is only a maintenance and packaging choice. The official source tree is:

`perf_benchmark/plugins/{dataset,workload,protocol,selection,delivery}`

Each Plugin has one canonical identity, one strict configuration root, one lifecycle scope, one failure
fate, a manifest, an executable factory, and its own conformance tests. The Catalog binds each Activation
independently; no Plugin implicitly activates another Plugin.

Cancellation is a Workload-owned policy executed by the fixed Chassis runtime:

- Omitting `cancel` means no cancellation. An empty object is invalid.
- `cancel.chunk` and `cancel.time` are independently optional bounded distributions; at least one is
  required when the policy is present. The two thresholds may be configured together and the first
  threshold reached wins.
- `chunk` counts only non-empty standard Output Chunk events. It is rejected for non-streaming
  requests and for protocols without the Output Chunk capability. Non-streaming requests support only
  `time`.
- `time` is measured from the Attempt's Transport Runtime handoff, immediately before request send,
  not from preparation, encoding, task creation, or worker scheduling.
- A cancellation is request-addressed and affects only the current Attempt. Transport propagation may
  use stream reset or connection close, while propagation failure does not change the policy outcome.
- A valid chunk is recorded before a chunk-triggered cancellation. Later chunks are not awaited. A
  response completion that is already observed wins over a same-time trigger, and cancellation never
  rewrites a completed, failed, or timed-out response.
- The same policy applies to measured Attempts, warmup Attempts, and retry Attempts. Every Attempt gets
  its own threshold sample from the stable seed context.

Retry remains a Logical Request policy. A cancelled Attempt is retryable only when its cancellation
reason is included in the configured retry reasons and the Logical Request has not exhausted
`max_retries`. A retry creates a new Attempt, retains the Logical Request identity and ordinal, and
does not create a new selection or conversation turn.

API keys are runtime-only environment inputs. `PERF_TARGET_API_KEY` and `PERF_TARGET_API_KEYS` are
mutually exclusive; values are trimmed, validated for emptiness, duplicates, and control characters.
The Protocol Plugin owns authentication and the selector. Round-robin uses the Chassis-owned stable
Logical Request ordinal, so retries retain the same key slot. Weighted random selection is deterministic
from the Global Seed, Logical Request identity, and ordinal. Static non-secret headers are allowed;
a managed API key overrides static `Authorization`, while no managed key preserves static authorization.

Persistent views retain header names and selector/configuration identity only. Runtime values are passed
to the worker through an explicit environment boundary and are reinjected before Definition validation.
The Web envelope, Run Snapshot, hashes, Run/Trial provenance, diagnostics, facts, and reports contain no
credential values.

## User Stories

1. As a benchmark operator, I want to select one complete workload capability as one Activation, so that I do not need to understand private scheduling Policies.
2. As a benchmark operator, I want to select one complete protocol capability as one Activation, so that authentication, headers, timeout, encoding, decoding, and error classification cannot drift apart.
3. As a benchmark operator, I want to select one complete dataset capability as one Activation, so that source loading and normalization are not split into a hidden Plugin chain.
4. As a benchmark operator, I want official Plugin source files grouped directly by capability, so that maintenance does not require navigating an artificial `official/` layer.
5. As a benchmark operator, I want official and third-party Plugins to obey one contract, so that a Plugin can be replaced without a special runtime path.
6. As a configuration author, I want every Activation to have a unique name, canonical identity, scope, criticality, and strict config, so that invalid composition fails before I/O.
7. As a configuration author, I want Plugin defaults to be normalized by the Plugin schema, so that effective values are explicit and reproducible.
8. As a configuration author, I want missing or duplicate exclusive providers to fail explicitly, so that the Chassis never invents a provider.
9. As a Plugin author, I want the Catalog to reject unknown Host Contracts and duplicate identities, so that integration mistakes are detected at startup.
10. As a Plugin author, I want an executable factory to be the behavior authority for my Plugin, so that metadata cannot activate a capability that has no implementation.
11. As a Plugin author, I want to publish through the same entry-point group as official Plugins, so that installation and discovery are uniform.
12. As a Host maintainer, I want the Catalog and Contract Bindings frozen before preparation, so that installing another Plugin cannot mutate an active Run.
13. As a Host maintainer, I want no fallback, migration, alias, or name-tail dispatch path, so that there is one source of configuration and runtime truth.
14. As an auditor, I want the Run Snapshot to record the complete Plugin Set and Contract Bindings, so that a Run can be reproduced without the current Catalog.
15. As a benchmark operator, I want cancellation to be opt-in by omission, so that existing Runs do not cancel accidentally.
16. As a benchmark operator, I want to cancel one request by chunk count, so that I can simulate a user stopping a streaming response after partial output.
17. As a benchmark operator, I want to cancel one request by elapsed time, so that I can simulate a user abandoning a slow response.
18. As a benchmark operator, I want chunk and time thresholds to be sampled from the same bounded-distribution vocabulary, so that experiments use one documented configuration model.
19. As a benchmark operator, I want fixed and randomized thresholds represented by the distribution itself, so that no redundant mode or probability field can diverge from execution.
20. As a benchmark operator, I want non-streaming cancellation to support time only, so that a response without chunks cannot be configured with an impossible trigger.
21. As a benchmark operator, I want cancellation time to begin when the request enters Transport Runtime, so that preparation and encoding latency are not counted as user wait time.
22. As a benchmark operator, I want only the addressed Attempt to be cancelled, so that concurrent requests and the shared connection pool remain isolated.
23. As a benchmark operator, I want partial output and cancellation diagnostics retained, so that an interrupted request remains auditable.
24. As a benchmark operator, I want completion to win over a same-time cancellation, so that a successful response is never rewritten as cancelled.
25. As a benchmark operator, I want the Nth valid chunk recorded before cancellation, so that cancellation facts and output facts agree.
26. As a benchmark operator, I want warmup and retry Attempts to obey the same cancellation policy, so that measured and unmeasured lifecycle paths are consistent.
27. As a benchmark operator, I want cancellation metrics excluded from successful-response aggregates, so that cancellation does not inflate latency or throughput conclusions.
28. As a benchmark operator, I want a cancelled Logical Request to retry only for explicitly configured reasons, so that retry behavior is deliberate.
29. As a benchmark operator, I want retries to retain Logical Request identity and ordinal, so that retries do not change selection or API-key assignment.
30. As a benchmark operator, I want retry exhaustion and backoff to remain bounded, so that cancellation simulation cannot create unbounded work.
31. As a benchmark operator, I want one API key to work without changing configuration, so that simple deployments remain simple.
32. As a benchmark operator, I want a comma-separated API-key pool from the environment, so that concurrent load can use multiple credentials without persisting them.
33. As a benchmark operator, I want round-robin assignment to be stable by Logical Request ordinal, so that repeated Runs are reproducible and retries retain their slot.
34. As a benchmark operator, I want deterministic random or weighted selection from the Global Seed, so that key assignment is replayable without a shared mutable RNG.
35. As a benchmark operator, I want conflicting single-key and multi-key environment variables rejected, so that credential selection is never ambiguous.
36. As a benchmark operator, I want static authorization headers preserved when no managed key is configured, so that existing non-secret authentication remains usable.
37. As a security-conscious operator, I want API-key and header values absent from Web config files, snapshots, hashes, provenance, logs, facts, and reports, so that benchmark artifacts are safe to retain.
38. As a security-conscious operator, I want persisted header names retained without values, so that configuration shape remains inspectable without leaking credentials.
39. As a Web operator, I want the worker to receive runtime credentials only through its process environment, so that the persisted Definition remains secret-free.
40. As a result consumer, I want cancellation facts and retry history to be visible without response payloads, so that interrupted Runs remain diagnosable.
41. As a maintainer, I want Dataset, Workload, Protocol, Selection, and Delivery conformance tests to enumerate all official Plugin identities, so that a new official Plugin cannot bypass the standard.
42. As a maintainer, I want legal capability-compatible Plugin combinations tested automatically, so that composition behavior is covered beyond one happy-path fixture.
43. As a maintainer, I want incompatible modality, streaming, cardinality, and cancellation combinations rejected before target I/O, so that failures are cheap and explicit.
44. As a release maintainer, I want CLI and Web to compile the same Definition, so that presentation does not change cancellation, retry, authentication, or Plugin semantics.
45. As a release maintainer, I want non-E2E tests, Ruff, compile checks, import boundaries, code-size gates, and documentation checks green, so that the refactor remains maintainable.

## Implementation Decisions

- The Benchmark Chassis remains the sole owner of Run, Trial, Session, Logical Request, Attempt,
  Permit, scheduling, Transport Runtime, authoritative facts, projections, resource bounds, and
  lifecycle terminal semantics.
- The public Plugin model is the only user-facing composition model. Internal Policies, middleware,
  observers, diagnostics, transport implementations, and fact storage may remain modular but are not
  independently activated or discovered.
- Official Plugin implementations live directly under the five capability directories
  `dataset`, `workload`, `protocol`, `selection`, and `delivery`. The directory names are source and
  packaging organization only; they are not runtime Plugin categories or dependency boundaries.
- Every official Plugin module owns its strict schema, manifest, executable factory, contract
  declaration, registration function, and conformance cases. A central registration module may list
  those registrations explicitly but may not dispatch on a Plugin name or `kind`.
- The official distribution may bundle all official Plugin identities. A third-party distribution
  publishes through the same discovery and contract mechanism. Neither distribution type receives a
  special runtime branch.
- A Plugin Descriptor contains canonical identity, version, scope, strict config schema, provided
  Typed Host Contracts, and executable factory metadata. Activation validates and freezes normalized
  config before Dataset preparation, target preflight, or worker start.
- Contract cardinality and capability compatibility are validated before network I/O. No provider is
  selected by installation order, activation name, name suffix, inferred preference, fallback, or
  compatibility conversion.
- The Chassis may pass typed domain values and artifacts between Plugins, but an Activation cannot
  reference, resolve, or activate another concrete Plugin.
- Legacy top-level configuration, old Slot-shaped public configuration, aliases, migration code, and
  silent fallback paths are removed once callers move. No compatibility layer is added.
- Workload Plugin configuration owns `cancel` and `retry`; Protocol Plugin configuration owns endpoint,
  authentication, headers, timeout, encoding, and decoding. API-key selection is internal to Protocol.
- Cancellation configuration is exactly a pair of optional bounded distributions (`chunk`, `time`),
  with the presence validator and streaming/non-streaming capability rules defined above. There is no
  probability field and no mode field.
- Cancellation threshold sampling is keyed by Global Seed, Trial, Logical Request, and Attempt. The
  sampler uses the canonical distribution contract and explicit duration units; it is deterministic for
  the same effective inputs.
- Transport Runtime exposes a request-addressed handoff and cancellation port. Handoff starts the time
  clock; cancellation propagation is idempotent and scoped to the active Attempt.
- Response decoding emits Chassis-owned immutable events. Only non-empty text/tool output events count
  as Output Chunks. Completion ordering, batch stopping, partial result retention, and propagation
  diagnostics follow the Chassis cancellation contract.
- Retry is resolved at Logical Request lifecycle level. A retry creates a new Attempt with the same
  Logical Request identity and ordinal and with a freshly sampled Attempt threshold; retry does not
  create a new selection or Session Turn.
- API-key values are accepted only from `PERF_TARGET_API_KEY` or `PERF_TARGET_API_KEYS`. Protocol
  config may declare selection strategy and weights but never key values. Single and pool variables are
  mutually exclusive; invalid values fail before preparation.
- Round-robin selection uses a stable Chassis-owned Logical Request ordinal. Random selection derives a
  deterministic keyed stream from Global Seed and request identity. Static `Authorization` is overridden
  only when a managed key is present.
- Runtime-only header values are passed to a Web worker through an explicit environment envelope. The
  persisted Definition and every persistence/provenance path retain only header names and non-secret
  configuration identity. Header values are never included in hashes or diagnostics.
- Cancellation, retry, and API-key facts are recorded as redacted operational facts. Cancellation
  Attempts are not treated as successful responses by Result Projection, while partial facts and retry
  relationships remain available for audit.
- The highest acceptance path is a deterministic local Run from Definition through Catalog activation,
  frozen Snapshot, Dataset preparation, LoadEngine execution, SQLite facts, provenance, Projection, and
  the equivalent CLI/Web result. Focused tests use `compile_definition` for public composition and
  `LoadEngine.run_trial` for cancellation/retry behavior.

## Testing Decisions

- Tests assert observable configuration, lifecycle, facts, provenance, metrics, and error behavior.
  They do not assert private registry collections, helper call counts, task handles, package internals,
  or concrete SQL layout unless the schema contract requires it.
- Catalog tests cover startup discovery, official roster enumeration, duplicate identity rejection,
  unknown Contract rejection, frozen-catalog mutation, strict extra-field rejection, executable
  factories, repeated Activations, scope, criticality, and manifest identity.
- Per-Plugin conformance tests cover every official Dataset, Workload, Protocol, Selection, and
  Delivery identity. The test harness automatically enumerates all installed official identities and
  fails when one has no conformance case.
- Plugin matrix tests enumerate legal Dataset/Workload/Protocol/Selection/Delivery combinations from
  declared capabilities and assert that each legal combination compiles and that incompatible modality,
  streaming, cardinality, and cancellation combinations fail before target I/O.
- Definition tests cover arbitrary Activation names, normalized defaults, path resolution, duplicate
  names, missing and excessive providers, no-I/O failure, secret rejection, and deterministic
  Snapshot identity.
- Cancellation tests use the existing decoder, Transport Runtime, observer, and `LoadEngine.run_trial`
  seams to cover fixed and sampled chunk/time thresholds, both-trigger races, handoff timing, completion
  precedence, batch stopping, concurrent request isolation, connection reuse, pre-header cancellation,
  propagation failure, idempotence, warmup, retry, partial facts, and cancellation metrics.
- Non-streaming tests prove that time cancellation is accepted and chunk cancellation is rejected.
  Streaming tests prove only standard non-empty Output Chunks count and that the Nth chunk is persisted
  before cancellation.
- Retry tests prove Logical Request identity, Attempt identity, ordinal retention, explicit reason
  filtering, bounded max retries, deterministic backoff, and retry provenance.
- API-key tests cover single key, pool parsing, mutual exclusion, empty/duplicate/control-character
  rejection, round-robin ordinal assignment, deterministic weighted random assignment, retry retention,
  static authorization precedence, redacted diagnostics, and absence of values from persistence.
- Web tests cover the secret-free config envelope, header-name retention, runtime environment injection,
  worker reinjection before Definition validation, historical Run loading, and parity with headless
  Definition compilation.
- The final qualification runs focused suites first, then all non-E2E tests, Ruff, compileall, import
  boundaries, code-size gates, lock consistency, documentation checks, and `git diff --check`.
  Docker/network/model E2E remains a separately reported environment qualification.

## Out of Scope

- A runtime `official` Plugin layer, separate official runtime standard, or a built-in-vs-third-party
  execution branch.
- Making every internal Policy, Component, middleware, observer, transport, or storage module a Plugin.
- Plugin-to-Plugin dependency graphs, transitive activation, service locators, hot install/reload,
  permission sandboxes, external Plugin processes, or arbitrary remote code loading.
- New workload modes, vendor protocols, dataset formats, result formulas, UI pages, or metrics unrelated
  to these contracts.
- API-key values in YAML, TOML, CLI flags, Benchmark Definitions, Activation config, or any persisted
  artifact.
- Random cancellation based on a separate probability field, cancellation of an entire Run by a
  request-level policy, or chunk cancellation for non-streaming responses.
- Replacing the Authoritative Fact Store, changing existing fact/metric meanings, or allowing
  cancellation and retry to rewrite completed response facts.
- Resuming a crashed Trial by concatenating execution windows, or using cancellation as a reason to
  select another Dataset Profile or Protocol.
- Docker, real target service, external network, MySQL, or model-download execution as a prerequisite
  for local implementation verification.

## Further Notes

- This document supersedes the fragmented independent-Plugin and request-cancellation planning notes
  for the combined implementation. Existing accepted domain ADRs remain authoritative where they define
  lifecycle, facts, protocol incompatibility, session retry, secret handling, or Plugin packaging.
- The official source directory decision is packaging-only: `perf_benchmark/plugins/...` is deliberately
  not a runtime composition boundary. A future third-party package must pass the same Catalog,
  conformance, matrix, provenance, and security tests.
- Implementation must proceed through approved tracer-bullet tickets. No code changes should begin from
  this spec alone; each ticket must be confirmed before the `implement` workflow starts.
