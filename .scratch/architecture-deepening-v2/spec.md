# Architecture Deepening v2: Frozen Execution, Sweep Evidence, Trial Preparation, and Attempt Lifecycle

Status: resolved
Triage: resolved

## Problem Statement

As a performance engineer maintaining `perf-benchmark`, I need the benchmark's frozen execution
identity, versioned Sweep Point facts, pre-runtime Trial Preparation, and Attempt lifecycle to remain
reproducible and testable as the codebase evolves. The current deep modules provide strong seams, but
four important clusters still leak knowledge into callers:

- `ComponentGraph` freezes Plugin identity and normalized config, but Selection and Trial/Warmup
  assembly still accept parallel Pydantic Plugin config and validate mostly by Plugin name. The
  persisted manifest can therefore describe one frozen config while an adapter executes another.
- Sweep Point aggregation writes versioned facts, while comparison, console, remote projection, and
  CLI consumers each know the `scope`, formula version, statistic suffixes, anchor Trial storage,
  availability, qualification, and sample-count conventions. `Sweep Point Evidence` is not yet a
  single read-side test surface.
- `Trial Preparation` is spread across Trial description, required-unit estimation, Selection creation,
  fixed/adaptive/length-pair allocation, and final identity freezing. Callers must remember the order,
  and adaptive paths reproduce demand arithmetic and allocation semantics instead of using one workflow.
- `LoadEngine` has a small public `run_trial(...)` interface but its implementation interleaves the
  deterministic Trial loop with per-Attempt spec creation, lifecycle transitions, observer/client
  execution, cancellation conversion, terminal facts, and cleanup. Independent and Session dispatch
  paths can drift in their knowledge of that ordering.

This friction lowers locality for maintainers, reduces leverage for callers, and leaves gaps in the
interface-as-test-surface contract. The work must preserve bounded memory, deterministic seeds and
ordering, prepared/Selection immutability, complete persisted facts, canonical schema v5, formula
versions, CLI/TOML behavior, and the accepted ADRs.

## Solution

Deepen the four existing areas in dependency order, using existing public seams and deleting replaced
parallel knowledge after each migration:

1. Make frozen `ComponentGraph` Plugin bindings authoritative for Plugin execution. Selection,
   Trial Planner, and Warmup Planner adapters reconstruct strict Plugin config from the binding and
   fail before artifacts or target I/O when a legacy parallel config disagrees. Dataset factories and
   scheduling policies that already consume binding snapshots remain behaviorally unchanged. Target
   endpoint credentials, Prepared Dataset, Workload, and runtime output paths remain independent
   domain inputs rather than being forced into Plugin binding config.
2. Deepen the canonical `Sweep Point Evidence` read-side module. It owns supported formula-version
   selection, persisted statistic decoding, point/metric qualification, availability and sample-count
   validation, and typed immutable evidence facts. Comparison, console, remote projection, and CLI
   adapters consume that evidence without raw SQL, tuple indexes, suffix parsing, or local
   re-qualification. SQLite facts, schema, formulas, and report column semantics remain unchanged.
3. Deepen `Trial Preparation` around the full pre-runtime workflow from workload demand and warmup
   rules through frozen Selection and Trial Allocation facts. Fixed, adaptive, length-pair, and single
   paths share one demand and identity workflow; adaptive lazy claiming remains an internal strategy,
   while `SelectionAllocator` remains the fixed module for rank ranges, reuse/disjoint semantics,
   shortage diagnostics, and allocation identity. Exact arithmetic is computed once and reused for
   validation, reservation, and final allocation.
4. Concentrate the per-Attempt lifecycle inside a private module owned by `LoadEngine`. It owns spec
   creation, lifecycle transitions, observer/client invocation, exception and cancellation conversion,
   terminal fact selection, and idempotent per-Attempt cleanup. `LoadEngine` retains clock, tick order,
   policy invocation, cross-Attempt dispatch ordering, runtime state, limits, drain, Trial cleanup,
   Session cleanup, and final snapshots. No second public scheduler or Attempt executor is introduced.

The highest external acceptance seam is the existing application/CLI Run seam: construct strict
configuration, run against deterministic local adapters, and assert traffic, Selection/Allocation
identity, persisted facts, evidence, report/export behavior, and exit status. Existing
`LoadEngine.run_trial(...)` and canonical SQLite query seams remain the focused sub-seams; no new
public seam is required.

## User Stories

1. As a benchmark operator, I want frozen Plugin identity and executed Plugin config to be the same fact, so that a Run can be reproduced from its manifest.
2. As a benchmark maintainer, I want Selection, Trial Planner, and Warmup Planner factories to reconstruct strict config from frozen bindings, so that callers do not maintain parallel Plugin config.
3. As a safety reviewer, I want same-name/different-config binding mismatches to fail before Selection artifacts or target I/O, so that invalid preparation cannot look like a Run.
4. As an operator, I want Prepared Dataset, Workload, target endpoint, secrets, and output paths to remain domain inputs, so that Plugin bindings do not absorb unrelated runtime state.
5. As an audit consumer, I want persisted domain config to remain complete while every Plugin field matches its binding, so that the manifest remains useful without duplicating authority.
6. As a benchmark maintainer, I want post-freeze mutation of source Pydantic config to have no effect on execution, so that freeze is meaningful rather than cosmetic.
7. As a capacity analyst, I want one canonical Sweep Point Evidence interpretation, so that every report and exit decision uses the same facts.
8. As a report consumer, I want Point qualification and per-metric availability to remain distinct, so that an under-sampled metric is not presented as a qualified value.
9. As a results maintainer, I want unknown evidence formula versions to fail explicitly, so that a new formula cannot be guessed from an old encoding.
10. As a results maintainer, I want invalid sample counts and availability combinations to be rejected, so that malformed facts do not silently qualify a Sweep Point.
11. As a console user, I want Sweep Point Evidence to render consistently with HTML, CSV, XLSX, and comparison output, so that format choice does not change benchmark meaning.
12. As a remote-sync consumer, I want remote payloads to use the same typed evidence facts as local reports, so that remote and local views remain auditable.
13. As a CLI user, I want exit status to consume persisted qualification through the canonical evidence module, so that resume and fresh execution make the same decision.
14. As a large-data maintainer, I want evidence reading to be streamed or batched, so that memory depends on configured batches and one Point rather than all Run facts.
15. As a benchmark operator, I want Trial Preparation to validate workload demand before any target request, so that impossible Trials fail locally with exact shortfall diagnostics.
16. As a Trial planner, I want single, fixed Sweep, adaptive Sweep, and length-pair paths to share one preparation workflow, so that allocation semantics cannot drift by path.
17. As a reproducibility analyst, I want exact warmup ratio and measured multiplier arithmetic to be computed once, so that config validation, reservation, and final allocation agree.
18. As a Selection user, I want reuse/disjoint policy and warmup/measured exclusion preserved, so that repeated Trials use the declared cohort semantics.
19. As a data auditor, I want Selection and Trial Allocation facts to retain counts, rank references, allocation hashes, and unit-ID hashes, so that prepared data can be traced without loading it into Python.
20. As an adaptive Sweep user, I want lazy allocation claims to preserve the same identity and shortfall rules as fixed allocation, so that adaptive execution remains comparable.
21. As a memory reviewer, I want Trial Preparation to remain disk-backed and bounded, so that prepared dataset size does not become process memory.
22. As a runtime maintainer, I want one private Attempt lifecycle implementation for Independent and Session dispatch, so that retry, cancellation, observer, and terminal semantics have locality.
23. As a runtime maintainer, I want the private lifecycle module to accept already-resolved dependencies, so that it never creates clients, reads config, queries registries, or writes SQLite directly.
24. As a scheduler maintainer, I want `LoadEngine` to retain deterministic cross-Attempt event ordering, so that completion/timer/Permit/input precedence remains unchanged.
25. As a results analyst, I want each Logical Request to have one terminal outcome and each retry to have a distinct Attempt fact, so that retries cannot inflate headline throughput.
26. As a failure analyst, I want completed Attempt facts preserved when another sink fails, so that cleanup does not erase auditable work.
27. As a Session operator, I want Session Turn failures to produce the same Attempt terminal semantics as Independent failures, while preserving Session and Turn facts, so that domain distinctions remain explicit.
28. As a security reviewer, I want lifecycle error facts to redact prompt, response, secret, and request-body content, so that failure persistence is safe to audit.
29. As a cancellation reviewer, I want drain timeout and external cancellation to produce one terminal fact per in-flight Attempt and release all references, so that shutdown is deterministic.
30. As a test author, I want public application/CLI and `LoadEngine.run_trial(...)` tests to verify all four deepening areas, so that private collections and task handles are not the test surface.
31. As a release engineer, I want architecture, import-boundary, code-size, Ruff, compile, and non-E2E regression gates to remain green, so that deepening pays net leverage rather than adding parallel paths.
32. As an operator, I want CLI, TOML, Docker, Helm, result schema, formulas, report columns, remote sync, and five workload semantics unchanged, so that this is an internal architecture improvement.

## Implementation Decisions

- Treat this as a behavior-preserving internal refactor. Do not change CLI/TOML contracts, defaults,
  target semantics, schema v5, formulas, report columns, or deployment artifacts.
- Use the existing application/CLI Run seam as the primary acceptance seam. Keep
  `LoadEngine.run_trial(...)` as the only public runtime execution seam and canonical SQLite facts as
  the read-side source of truth.
- For Plugin execution, binding-owned name/version/factory/normalized config/capabilities are
  authoritative. Prepared Dataset, Workload, target endpoint/secret, and runtime output path remain
  separate domain inputs. During migration, equal canonical values may be accepted; differing values
  fail before artifact publication or target I/O. Remove parallel Plugin config parameters after callers
  migrate.
- Persist complete domain Selection/Trial config, but derive all persisted Plugin fields from bindings
  and validate equality before publication.
- Define `Sweep Point Evidence` as a versioned, immutable fact interpretation. Read only supported
  formula versions, reject unknown versions and inconsistent counts, preserve point versus metric
  availability, and never recompute qualification in consumers. Keep raw metric facts and historical
  formula points unchanged.
- Provide bounded or streaming evidence reads. Do not introduce a full-Run Python collection as a
  convenience.
- Define `Trial Preparation` as pre-runtime demand, Selection, and Allocation orchestration. Use one
  exact arithmetic implementation for fixed, adaptive, length-pair, and single demand. Keep
  `SelectionAllocator` as the internal fixed module; adaptive lazy claims cannot create a second
  identity or shortfall protocol.
- Keep warmup/measured cohorts, reuse/disjoint semantics, rank references, allocation hashes, and
  unit-ID hashes complete and frozen before runtime. Runtime reads, but does not recalculate or mutate,
  these facts.
- Keep Attempt lifecycle private to `LoadEngine` implementation. It owns per-Attempt spec/lifecycle,
  observer/client invocation, cancellation/error conversion, terminal fact selection, and idempotent
  per-Attempt cleanup. LoadEngine/runtime state owns clock, tick precedence, cross-Attempt ordering,
  limits, drain, Session cleanup, and final snapshots.
- Inject already-resolved ProtocolClient and observer adapters. The private Attempt module does not
  create dependencies, read config, query registries, or write SQLite.
- Preserve Logical Request/Attempt/Session/Post-process Execution distinctions and redaction rules.
- Work in dependency order: frozen binding authority, Sweep Point Evidence, Trial Preparation, then
  private Attempt lifecycle. Each phase replaces duplicated knowledge and removes its obsolete tests;
  it must not add a compatibility facade or parallel orchestration path.
- Record a separate ADR only if implementation exposes a hard-to-reverse trade-off about persisted
  evidence representation, schema, error facts, or adapter ownership.

## Testing Decisions

- The interface is the test surface. Assert external behavior, immutable facts, error classification,
  ordering, qualification, identity, and resource effects; do not inspect private collections, task
  handles, timer heaps, raw cursors, manifest paths, or tuple indexes.
- Plugin binding tests should mutate source config after freeze, construct same-name/different-config
  mismatches, assert pre-I/O failure, reconstruct strict config for Selector/Orderer/Trial/Warmup, and
  compare persisted binding config with executed config. Use existing component-freeze and plugin
  assembly tests as prior art.
- Sweep Point Evidence tests should create persisted fixtures for qualified points, unavailable
  metrics, malformed counts, unknown versions, and historical facts. Compare console, report, remote,
  and CLI outcomes through their existing seams. Add a staircase high-water assertion for bounded reads.
  Use repetition, report export, CLI exit-code, and post-run projection tests as prior art.
- Trial Preparation tests should exercise all four preparation modes, exact decimal/rational rounding,
  fixed versus adaptive identity, length-pair overrides, warmup/measured exclusion, reuse/disjoint,
  shortfall before target I/O, persisted rank/hash facts, seed reproducibility, and bounded preparation
  memory. Use Selection allocation, config validation, application Run, and large-data tests as prior art.
- Attempt lifecycle tests should cover Independent and Session scheduled/started/response/terminal sink
  failures, retry identity, observer/client errors, drain timeout, external cancellation, terminal fact
  uniqueness, redaction, reference release, and deterministic same-tick ordering. Run them through
  `LoadEngine.run_trial(...)` and application phase tests, not private state.
- After each phase run focused tests, Ruff, compileall, import-boundary and code-size gates, `git diff
  --check`, then the complete non-E2E suite. Docker, network, model, MySQL, and production-data E2E
  remain explicitly out of scope unless authorized.

## Out of Scope

- No public second scheduler, public Attempt executor, mode-specific runtime loop, or compatibility
  facade.
- No SQLite schema migration, metric formula change, reproject behavior change, report column change,
  remote payload semantic change, or deletion of raw facts.
- No change to Prepared Dataset caching, Selection database schema, WorkloadFeed, five workload
  semantics, Logical Request/Attempt/Session meanings, or warmup/measured policy.
- No moving target endpoint/secret, Prepared Dataset, Workload, or runtime output paths into Plugin
  bindings.
- No full-Run evidence materialization, DataFrame conversion, list-based prepared data, or unbounded
  diagnostic collection.
- No external Plugin discovery, new Hub/resource adapter matrix, new protocol adapter, or broad error
  hierarchy migration.
- No Docker, Helm, MySQL, model download, network, production-data, commit, push, or generated artifact
  changes.

## Further Notes

- `Sweep Point Evidence` and `Trial Preparation` are now canonical terms in `CONTEXT.md`.
- The four candidates came from recent architecture hotspots and passed the deletion test; already
  accepted deep modules such as DatasetPipeline, WorkloadFeed, TrialProjection, PersistedFactIngestion,
  PostProcessExecutions, and the public LoadEngine seam are deliberately not re-split.
- The highest leverage first implementation is frozen binding authority because it closes a direct
  reproducibility gap and affects Selection, Trial/Warmup, and downstream manifest facts.
- Implementation should remain incremental and blocker-aware: a later ticket must not introduce a
  second seam while an earlier phase still leaves parallel authority in place.
