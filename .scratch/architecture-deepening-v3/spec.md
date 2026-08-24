# Architecture Deepening v3: Fact Acceptance, Projection Evidence, Trial Progress, and Selection Materialization

Status: resolved
Triage: ready-for-agent

## Problem Statement

As a performance engineer maintaining `perf-benchmark`, I need four existing deep seams to remain
small and authoritative while their implementations absorb the complexity that currently leaks across
callers. Recent changes show repeated friction in fact-ingestion lifecycle handling, result projection,
unified Trial scheduling, and Selection/materialization. The current implementations are behaviorally
correct but combine several responsibilities behind interfaces that expose too much of their internal
shape.

This creates four forms of architectural drag:

- Durable Fact Acceptance combines Run and Trial lifecycle writes, WAL durability, duplicate handling,
  bounded backpressure, worker shutdown, and arrival/request/Session fact writers. A lifecycle change
  requires understanding the queue and all fact-family SQL paths at once.
- Trial Projection combines bounded fact reads, frozen policy interpretation, occupancy/window metrics,
  quality qualification, diagnostics, metric-point persistence, and Trial completion in one large
  transaction. Formula changes are difficult to test without recreating a full SQLite fixture.
- The unified LoadEngine loop combines progress decisions, same-tick ordering, Attempt retry and
  cancellation, Session transitions, drain, cleanup, and terminal facts. The accepted single loop is
  correct, but its implementation seam is broad enough that lifecycle changes require broad runtime
  tests.
- SelectionAssembly combines Selection Policy execution and rank identity with protocol validation,
  token counting, media/context preparation, artifact staging, publication, and cleanup. Selection
  semantics can therefore be coupled to prepared payload details.

The user needs these modules deepened without changing benchmark semantics, schema, formulas, CLI or
deployment contracts. The work must preserve bounded memory, deterministic ordering, frozen Selection
and Trial inputs, complete Persisted Run Facts, payload redaction, and the ADRs that define the
Benchmark Chassis.

## Solution

Deepen the four existing public seams in dependency order. Each phase keeps the highest existing
interface, moves related knowledge behind private typed seams, deletes duplicated knowledge from
callers, and proves behavior through the public interface before removing implementation-specific
tests.

1. **Durable Fact Acceptance** remains the sole public fact-ingestion interface. It owns event
   acceptance, identity deduplication, payload-free conversion, WAL recovery, bounded backpressure,
   lifecycle close/reopen, and atomic batch completion. Arrival, Logical Request/Attempt, and Session
   writers consume typed internal fact commands. The independent `AsyncLifecycleGate` module is
   removed because it has one production user and no independent domain meaning.
2. **Trial Projection** remains the sole projection interface. It reads only Persisted Run Facts,
   measured bounds, the Trial's frozen projection policy, and the current formula contract. A bounded
   typed read seam feeds internal metric/window/qualification implementation; one transaction publishes
   metric points, trial windows, diagnostics, qualification, and Trial status. Raw facts remain
   immutable and are never re-opened from Prepared Dataset or Prepared Workload artifacts.
3. **LoadEngine.run_trial(...)** remains the only runtime execution interface and the only bounded async
   loop. An internal Trial Progress Decision seam validates transitions from an immutable runtime view;
   an internal Trial Terminalization seam concentrates completion ordering, retry identity, drain,
   cancellation, cleanup, and terminal facts. The new seams do not own a clock, queue, task, network
   client, or second loop.
4. **Selection** remains the frozen ordered candidate result, followed by **Prepared Workload
   Materialization**. Selection owns eligibility, ordering, quota, randomness, rank allocation, and
   provenance. Materialization consumes the frozen Selection and owns protocol capability checks,
   token counting, media/context preparation, staging, atomic publication, cleanup, and diagnostics.
   It may not change Selection identity, rank allocation, selected count, or selected order.

The existing application/CLI Run seam is the highest end-to-end acceptance surface. The four focused
seams are retained as sub-surfaces because they already represent canonical module ownership:
`PersistedFactIngestion`, `TrialProjection.project(...)`, `LoadEngine.run_trial(...)`, and the
Selection-to-Prepared-Workload handoff.

## User Stories

1. As a benchmark operator, I want an accepted event to become recoverable evidence before it is queued for writing, so that a process crash cannot silently lose accepted facts.
2. As a results maintainer, I want duplicate event identities ignored at acceptance, so that WAL replay and retried publication remain idempotent.
3. As a performance engineer, I want event acceptance and queue backpressure to remain bounded, so that bursty publishers cannot make memory grow with workload size.
4. As a failure analyst, I want accepted events to contain no prompt, response, media, or credential payload, so that WAL recovery is safe to inspect.
5. As a lifecycle maintainer, I want close, cancellation, reopen, and worker failure to have one owner, so that late ingestion and cleanup semantics do not diverge.
6. As a results maintainer, I want arrival, Logical Request/Attempt, and Session facts to commit as one batch, so that partial facts cannot masquerade as complete evidence.
7. As an audit consumer, I want a failed fact-family write to retain its WAL input, so that restart can replay the whole batch without guessing which family committed.
8. As a benchmark maintainer, I want Run and Trial lifecycle facts to remain on the same public ingestion interface, so that the Authoritative Fact Store has one owner.
9. As a test author, I want to verify durability, deduplication, backpressure, replay, and close behavior through the ingestion interface, so that queue and gate internals remain replaceable.
10. As a results maintainer, I want fact-family writers to receive typed commands, so that adding a fact family does not make every writer parse every Host Event.
11. As a report consumer, I want Trial Projection to read only Persisted Run Facts and the frozen Trial policy, so that projection cannot silently change preparation or runtime meaning.
12. As a reproducibility analyst, I want projection to use the policy persisted at Trial start, so that a later configuration object cannot override historical semantics.
13. As a large-data operator, I want projection reads to be bounded or batched, so that Python memory depends on configured windows and batches rather than all Trial facts.
14. As a metric maintainer, I want formula and window calculations to receive typed read facts, so that formula tests do not need to reconstruct every SQLite table.
15. As a quality analyst, I want quality, SLO, stop, and client-health decisions to be derived from one projection implementation, so that console, report, export, and adaptive paths agree.
16. As a results maintainer, I want metric points, Trial windows, diagnostics, qualification, and Trial status committed atomically, so that a partially published projection cannot be reported as complete.
17. As an audit consumer, I want projection to leave Logical Request, Attempt, Session, and arrival facts unchanged, so that raw evidence remains the source of truth.
18. As a test author, I want projection rollback and policy-source behavior verified through `TrialProjection.project(...)`, so that the public interface remains the projection contract.
19. As a scheduler maintainer, I want every workload mode to continue using one `LoadEngine.run_trial(...)` loop, so that event ordering and bounded-memory enforcement remain unified.
20. As a scheduler maintainer, I want progress decisions to be validated against an immutable runtime view, so that malformed candidate, Attempt, or Session references fail locally.
21. As a runtime maintainer, I want Trial Progress Decision to return typed outcomes without owning tasks, queues, clocks, or clients, so that async resource ownership stays in LoadEngine.
22. As a cancellation reviewer, I want Trial Terminalization to enforce same-tick completion precedence, so that completion, timer, Permit, and input ordering remains deterministic.
23. As a retry reviewer, I want a retry to create a new Attempt while preserving Logical Request identity, so that retries remain auditable and do not inflate request identity.
24. As a Session operator, I want Session, Turn, Logical Request, and Attempt terminal facts to be unique and ordered, so that drain and cancellation cannot produce duplicate terminal outcomes.
25. As a failure analyst, I want cleanup errors and primary execution errors to preserve their existing precedence, so that diagnostics do not hide the root cause.
26. As a benchmark maintainer, I want progress and terminalization rules covered by typed internal tests without exposing runtime collections, so that implementation changes retain locality.
27. As a Selection user, I want eligibility, ordering, quota, randomness, rank allocation, and provenance frozen before materialization, so that a Prepared Workload is reproducible from its Selection.
28. As a workload maintainer, I want materialization to consume a frozen Selection without reselecting or reordering candidates, so that artifact creation cannot alter allocation semantics.
29. As a Protocol maintainer, I want protocol capability validation to belong to Prepared Workload Materialization, so that Selection remains independent of wire-format details.
30. As a dataset maintainer, I want token counting, media localization, and context preparation to belong to one materialization implementation, so that payload rules do not leak into rank selection.
31. As a memory reviewer, I want materialization to process candidates in bounded batches, so that process memory does not grow with the full Selection population.
32. As an artifact consumer, I want staging artifacts published atomically only after complete materialization, so that readers never observe a partial Prepared Workload.
33. As a failure analyst, I want materialization cancellation and failure to clean staging artifacts and retain sanitized diagnostics, so that incomplete payload artifacts cannot be reused.
34. As a reproducibility analyst, I want Selection identity, selected-count facts, rank allocation, and selected-ID hashes unchanged by materialization, so that preparation provenance remains stable.
35. As a test author, I want Selection tests to use candidate fixtures and materializer tests to use frozen Selection fixtures, so that neither suite depends on the other's private storage.
36. As an application maintainer, I want the application/CLI Run seam to exercise all four deepenings together, so that the internal refactors preserve end-to-end benchmark behavior.
37. As a release engineer, I want import-boundary, code-size, Ruff, compile, diff, and non-E2E regression gates to remain green after each phase, so that deepening removes duplication rather than adding layers.
38. As an operator, I want CLI, YAML, Docker, Helm, SQLite schema, metric formulas, report columns, remote delivery semantics, and five workload meanings unchanged, so that no operational migration is required.

## Implementation Decisions

- Treat this as a behavior-preserving internal refactor. Do not change public CLI/configuration
  contracts, result schema, metric formulas, report columns, remote delivery semantics, deployment
  assets, or workload meanings.
- Keep the existing application/CLI Run seam as the highest acceptance surface. Preserve the four
  canonical focused seams rather than introducing a new orchestration facade.
- Keep `PersistedFactIngestion` as the sole public fact-ingestion interface. Its implementation owns
  Run/Trial lifecycle writes, Durable Fact Acceptance, payload-free conversion, WAL recovery, bounded
  backpressure, close/reopen, and atomic fact batches.
- Convert a Host Event to typed internal fact commands once. Arrival, Logical Request/Attempt, and
  Session implementations must not each parse the complete event or carry payload-bearing data.
- Remove the standalone lifecycle-gate module after its behavior is owned by Persisted Fact Acceptance.
  Do not introduce a public SQLite adapter: there is one SQLite implementation and no real replacement
  seam. Keep SQLite work behind the existing results implementation.
- Preserve `ingest()` acceptance semantics: WAL durability and identity deduplication precede queue
  publication; durable-acceptance callbacks run only after acceptance; `flush()` and `close()` wait for
  batch completion; restart replays pending WAL events.
- Preserve one atomic transaction per fact batch. Arrival, request, Session, and WAL cleanup either all
  commit or all roll back. Raw facts remain immutable and authoritative.
- Keep `TrialProjection.project(TrialProjectionRequest)` as the sole public projection interface. It
  reads Persisted Run Facts, measured bounds, the frozen Trial projection policy, and the current formula
  contract only.
- Use a bounded typed read seam inside Trial Projection. Do not materialize all Trial request/session
  facts in Python, expose raw SQLite cursors, or re-open Prepared Dataset/Prepared Workload artifacts.
- Keep metric/window calculation, quality/qualification decisions, diagnostics, and publication inside
  the projection implementation. Publish metric points, Trial windows, diagnostics, qualification, and
  Trial status in one transaction; rollback on any failure.
- Keep `LoadEngine.run_trial(...)` as the only public runtime interface and one bounded async loop.
- Define Trial Progress Decision as an internal typed transition from an immutable runtime view. It may
  validate policy commands and return progress outcomes, but it may not own clocks, tasks, queues,
  clients, network I/O, or SQLite.
- Define Trial Terminalization as an internal implementation owner for same-tick precedence, retry
  identity, cancellation, drain, cleanup, and unique terminal facts. Preserve the existing event-order
  contract and ADR-0002's rejection of parallel workload runners.
- Keep Selection as the frozen ordered result of eligibility, ordering, quota, randomness, rank
  allocation, and provenance. Keep Prepared Workload Materialization as the consumer that validates
  protocol capabilities, counts tokens, prepares media/context, stages artifacts, publishes atomically,
  cleans failures, and records diagnostics.
- Materialization must not change Selection identity, selected order, rank allocation, selected count,
  or selected-ID hashes. It must process records in bounded batches and never load the whole Selection or
  Prepared Workload into Python.
- Remove obsolete parallel knowledge and private-seam tests after each migration. Do not add compatibility
  facades, fallback providers, migrations, second schedulers, public writer adapters, or broad new
  configuration layers.
- Record a separate ADR only if implementation reveals a hard-to-reverse trade-off about persisted fact
  evidence, projection representation, event terminal semantics, or artifact ownership.

## Testing Decisions

- The interface is the test surface. Assert external behavior, durable facts, identities, ordering,
  diagnostics, error precedence, qualification, resource effects, and memory bounds; do not assert
  private collections, task handles, queue internals, raw cursors, temporary artifact paths, or tuple
  indexes.
- Durable Fact Acceptance tests should cover WAL acceptance-before-queue, deduplication, payload-free
  replay, bounded queue/WAL high-water, backpressure, writer failure rollback, close cancellation,
  reopen, late ingest rejection, Run/Trial lifecycle facts, and all-family atomicity. Use the existing
  fact-ingestion, fact-WAL, lifecycle-hardening, and async-lifecycle tests as prior art, migrating the
  lifecycle cases to the public ingestion seam.
- Trial Projection tests should cover frozen policy sourcing, bounded typed reads, window boundaries,
  formula inputs, quality and availability decisions, diagnostics, one-transaction publication,
  rollback, and immutable raw facts. Use the existing Trial Projection, lifecycle-window, weighted
  throughput, report, and dedicated-fact tests as prior art.
- LoadEngine tests should cover all five workload modes through `run_trial(...)`, deterministic same-tick
  ordering, candidate/session reference validation, retry identity, cancellation, drain timeout,
  terminal fact uniqueness, cleanup precedence, bounded runtime state, and event publication. Typed
  progress/terminalization tests may use immutable runtime views and typed outcomes but must not read
  runtime private collections. Use the existing unified LoadEngine and Trial phase tests as prior art.
- Selection tests should cover deterministic eligibility, ordering, quota, randomness, rank allocation,
  provenance, identity hashes, and complete-sequence demand without invoking payload materialization.
- Materializer tests should consume frozen Selection fixtures and cover protocol capability checks,
  token/media/context preparation, bounded memory, staging publication, cancellation cleanup, sanitized
  diagnostics, unchanged Selection identity, and artifact completeness. Use existing fixed-allocation,
  route-execution, media, tokenizer, and prepared-feed tests as prior art.
- Add one application/CLI Run integration path that crosses the existing Run seam and proves the four
  implementations preserve persisted facts, report behavior, and exit semantics together.
- After each phase run focused tests, Ruff, compileall, import-boundary and code-size gates, and
  `git diff --check`; after all phases run the complete non-E2E suite. Docker, network, model download,
  MySQL, and production-data E2E remain out of scope unless separately authorized.

## Out of Scope

- No public second scheduler, mode-specific runner, public Trial Progress Decision interface, public
  Terminalization interface, or public fact-family writer interface.
- No public SQLite adapter or replacement Fact Store; the Authoritative Fact Store remains Chassis-owned
  and has one SQLite implementation.
- No SQLite schema change, migration, compatibility layer, formula change, metric-definition change,
  report-column change, Result Projection version change, or remote-payload semantic change.
- No full-Trial or full-Selection Python snapshot, DataFrame conversion, unbounded diagnostic collection,
  or memory limit tied to total record/token count.
- No change to Logical Request, Attempt, Permit, Session, Trial, Selection, Prepared Dataset, Prepared
  Workload, Workload Feed, or Post-process Execution meanings.
- No change to Plugin catalog, Plugin activation, protocol capability semantics, target credentials,
  Dataset Profile, tokenizer identity, prepared cache policy, or artifact retention policy.
- No external Plugin discovery, new dependency, new configuration section, fallback provider, migration,
  Docker/Helm change, network run, MySQL run, model download, commit, push, or generated result artifact.

## Further Notes

- The four candidates passed the deletion test during architecture review. The intent is to concentrate
  complexity behind existing seams, not to split files merely because they are large.
- The new glossary terms are Durable Fact Acceptance, Trial Progress Decision, Trial Terminalization,
  and Prepared Workload Materialization. They describe domain ownership and do not prescribe a public
  class hierarchy.
- Candidate order is the implementation order: fact acceptance first because recent lifecycle commits
  show active friction; projection second because it combines evidence interpretation and atomic write;
  LoadEngine third because ADR-0002 requires careful preservation of one loop; Selection/materialization
  fourth because ADR-0052 already defines the desired order.
- Each phase should delete the old duplicated knowledge and private tests in the same change. A phase is
  not complete if it only adds a new seam while callers still coordinate the old one.
- If implementation reveals a hard-to-reverse conflict with ADR-0001, ADR-0002, ADR-0003, ADR-0052,
  ADR-0064, ADR-0068, or ADR-0079, stop at that seam and record the conflict before changing behavior.
