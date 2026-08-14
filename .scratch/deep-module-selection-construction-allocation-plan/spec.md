# Deepen Selection, Workload Construction, Trial Allocation, and Execution Plan

Status: ready-for-agent
Type: task

## Problem Statement

From a benchmark operator's perspective, the same workload preparation intent is interpreted by several
competing modules before a Trial can start. A production Selection implementation and a second test-oriented
Selection implementation express different policy semantics. Workload Construction claims ownership of both
candidate indexing and materialization, but selected-candidate reading, token facts, Context, Media,
Protocol capability checks, and Prepared Workload publication are spread across callers. Fixed and adaptive
Trial paths each implement Pool cursor, reuse, exhaustion, rank ranges, and identity hashing. The Execution Plan
exposes preparation internals and requires callers to understand separate artifact cleanup paths.

The result is low depth at the seams: callers learn ordering and lifecycle rules that should be local to one
module. Tests can pass through a shallow or obsolete interface and still miss production behavior. A change to
Selection policy, complete Execution Sequence materialization, adaptive demand, or cleanup can require edits in
multiple callers and can create inconsistent identities or incomplete artifacts.

## Solution

Deepen the four existing modules without adding compatibility layers, migrations, configurable stage lists, or
new public plugin slots:

1. Keep one canonical Selection implementation. Delete the obsolete parallel Selection implementation and its
   tests that only exercise that seam.
2. Make Workload Construction the sole owner of candidate query and selected-candidate materialization through
   atomic Prepared Workload publication. Its implementation may retain internal seams for DuckDB, token facts,
   Context, Media, Protocol capability checks, and artifact writing.
3. Give Trial Allocation one implementation for fixed and adaptive Trial demands. Adaptive Search supplies the
   next demand; Trial Allocation owns Pool cursor, Pool Pass, reuse, `cycle`/`fail`, rank ranges, and hashes.
4. Make Execution Plan the sole lifetime owner of preparation artifacts. Load Execution consumes frozen Trial
   execution inputs and read-only execution facts, not raw preparation objects. Release is one idempotent
   operation that preserves any primary error.

The highest test seam is the frozen Execution Plan handoff. Module tests cross the canonical Selection,
Workload Construction, and Trial Allocation interfaces; one integration surface verifies that a plan produces
Load Execution inputs and releases all artifacts exactly once.

## User Stories

1. As a benchmark operator, I want one Selection policy implementation, so that configured input-token bounds,
   User Key quota, Selection Order, and Selection Demand have one reproducible meaning.
2. As a benchmark operator, I want obsolete Selection behavior removed, so that tests cannot report success for
   a path that Load Execution never uses.
3. As a workload preparation maintainer, I want Selection's temporary rank state to stay inside its consuming
   operation, so that no caller can leak or reopen a transient Selection artifact.
4. As a workload preparation maintainer, I want Selection to apply input-token eligibility before global
   priority, quota, and final demand, so that ADR-0055 and ADR-0057 remain observable through one interface.
5. As a workload preparation maintainer, I want complete Request Projection and Session candidates selected as
   whole Execution Sequences, so that no partial Session or interior Turn reaches Prepared Workload.
6. As a workload preparation maintainer, I want Candidate Token Index creation to remain on-demand, so that an
   ordinary Selection does not resolve or invoke a tokenizer unnecessarily.
7. As a workload preparation maintainer, I want Workload Construction to own candidate query and materialization,
   so that candidate membership and complete Sequence semantics cannot diverge between Selection and publication.
8. As a workload preparation maintainer, I want one-Turn and multi-Turn candidates to use the same materialization
   shape, so that Request View and Session View preserve one unified Execution Sequence model.
9. As a workload preparation maintainer, I want token, Context, Media, and target Protocol compatibility facts
   completed before publication, so that Prepared Workload is self-contained for Load Execution.
10. As a workload preparation maintainer, I want Prepared Workload publication to be atomic, so that a failure
    leaves no partial units, Turns, Media, or misleading artifact identity.
11. As a benchmark operator, I want fixed and adaptive Trial paths to allocate complete Execution Sequences using
    the same rules, so that warmup and measured demand have consistent counts and identities.
12. As an adaptive Run maintainer, I want Adaptive Search to submit only the next Trial demand, so that search
    policy cannot mutate Pool cursor or rank ownership.
13. As a Trial Allocation maintainer, I want `reuse` and `disjoint` relationships to be calculated in one module,
    so that Point Allocation and Repetition Allocation do not drift between fixed and adaptive paths.
14. As a Trial Allocation maintainer, I want `cycle` and `fail` exhaustion to be decided before a Trial starts,
    so that a Trial never grows its Allocation during Load Execution.
15. As a Trial Allocation maintainer, I want warmup and measured rank hashes produced by one implementation, so
    that persisted provenance can explain every allocation pass.
16. As a Load Execution maintainer, I want to consume a frozen Trial execution input, so that I do not reconstruct
    preparation facts or understand Selection storage.
17. As a Run composition maintainer, I want Execution Plan to own every Prepared Dataset, Candidate Token Index,
    Prepared Workload, and Prepared Media Store lifetime, so that cleanup ordering is local and deterministic.
18. As a Run composition maintainer, I want repeated release to be harmless, so that normal completion, failure,
    and cancellation can share one cleanup path.
19. As a Run composition maintainer, I want cleanup failures attached to a primary error instead of replacing it,
    so that the original benchmark failure remains actionable.
20. As an adaptive Run maintainer, I want an internal monotonic Trial issuance cursor, so that an immutable plan
    can issue the next bounded Trial without copying or mutating frozen preparation facts.
21. As a test author, I want tests to cross the highest existing seam, so that tests survive internal movement of
    DuckDB queries, Arrow writers, cursor arithmetic, and cleanup helpers.
22. As a test author, I want local-substitutable filesystem, DuckDB, Parquet, Media, and tokenizer dependencies,
    so that production behavior can be tested without network calls or real model services.
23. As a test author, I want fixed and adaptive allocation scenarios to share assertions for ranges, reuse,
    exhaustion, and hashes, so that one path cannot silently become a second implementation.
24. As a release maintainer, I want architecture documentation and code-size gates to name only live modules,
    so that deleted Selection seams are not reintroduced by future changes.

## Implementation Decisions

- Selection has one canonical implementation based on the existing typed Selection Policy and Selection Demand.
  The obsolete parallel Selection implementation and its downstream helpers are deleted; no compatibility module,
  migration, or fallback is added.
- Selection's temporary ranked candidate state is consumed within the Workload Construction operation. It is not
  exposed as a long-lived public artifact to Trial Assembly.
- Workload Construction receives one immutable request containing Workload View, Selection policy and demand,
  Context mode, token counter requirements, Media limits, frozen Protocol capability facts, live-text eligibility,
  and publication destination. It returns only after complete selected candidates have been validated and the
  Prepared Workload has been atomically published.
- Workload Construction owns complete Execution Sequence loading, Authoritative Turn Order validation, selected
  token fact completion, Context preparation, Media localization, Protocol capability validation, artifact
  identity, bounded staging, and publication. Wire encoding, authentication, and headers remain in Load Execution.
- Prepared Workload retains the fixed physical contract of `units.parquet`, ordered `turns.arrow`, `metadata.json`,
  and optional Prepared Media Store. The implementation must not reopen raw source, Profile, or Selection during
  Load Execution.
- Trial Allocation exposes a stateful `open` and `claim(TrialDemand)` shape. A claim is complete and immutable;
  it contains warmup and measured rank ranges, phase hashes, and allocation identity.
- Trial Allocation owns both fixed and adaptive cursor semantics, including Pool Pass, Point Allocation,
  Repetition Allocation, `reuse`, `disjoint`, `cycle`, `fail`, complete Sequence demand, envelope enforcement,
  rank range layout, and identity hashing. Adaptive Search owns only search order and next-demand derivation from
  versioned Result Projection.
- Execution Plan remains the immutable Workload Preparation result for configuration, artifact identities,
  frozen bindings, allocations, and diagnostics. An internal issuance cursor may advance monotonically without
  changing any frozen fact or already-issued Trial.
- Execution Plan is the sole lifetime owner of preparation artifacts and exposes one idempotent release operation.
  Cleanup proceeds in dependency-safe order; a primary error always wins, while cleanup failures are attached as
  cleanup diagnostics. Repeated release performs no work.
- Load Execution consumes plan-owned frozen Trial execution inputs and read-only facts through the highest stage
  seam. It must not call artifact-specific release methods or reconstruct preparation manifests.
- The Workload Preparation, Load Execution, and Result Processing ownership from ADR-0051 remains unchanged.
  Adaptive Runs continue to derive later Trials only from versioned Result Projection and the frozen preparation
  contract.
- Existing local-substitutable dependencies remain internal seams. No new port is introduced for a single adapter;
  existing Protocol adapters and tokenizer dependencies remain the only real replacement points.
- The implementation removes obsolete direct imports, updates architecture documentation and code-size gates, and
  does not preserve old public names solely for backward compatibility.

## Testing Decisions

- Tests assert observable behavior through module interfaces, not DuckDB tables, private cursor fields, staging
  directories, or helper call counts. Internal refactors must not require rewriting behavior assertions.
- Canonical Selection tests cover policy ordering, input-token eligibility, User Key quota, demand limits,
  deterministic identity, empty survivors, terminal shortfall, `cycle`, and on-demand Candidate Token Index.
- Workload Construction tests cover Request View and Session View, complete Execution Sequence membership and Turn
  order, token/context/media/protocol facts, bounded materialization, atomic publication, identity mismatch, and
  failure cleanup.
- Trial Allocation tests cover fixed and adaptive demands through the same claim interface, including warmup-first
  ordering, Point Allocation and Repetition Allocation, reuse/disjoint grouping, Pool Pass cycling, fail shortfall,
  adaptive envelope limits, rank ranges, and hashes.
- Execution Plan tests cover deeply frozen facts, monotonic Trial issuance, Load Execution handoff, sole artifact
  ownership, successful release, repeated release, cancellation cleanup, cleanup failure attachment, and primary
  error preservation.
- The highest integration seam prepares a frozen Execution Plan, consumes one or more Trial execution inputs in
  Load Execution, projects facts where adaptive decisions require it, and releases the plan once.
- Prior art is the existing preparation artifact tests, candidate token index tests, execution sequence contract
  tests, fixed allocation preparation tests, adaptive SLO tests, runtime graph handoff tests, and stage interface
  tests. New tests should extend those seams rather than introduce direct tests of deleted modules.
- Local-substitutable filesystem, DuckDB, Parquet, Arrow, Media, and deterministic tokenizer substitutes are used
  in unit and integration tests. Network, real model, Docker, MySQL, and external E2E remain outside the default
  test command.

## Out of Scope

- Changing TOML configuration names, trial mode meanings, Selection Policy semantics, or workload view semantics.
- Changing Prepared Workload physical files, Result Facts schema, metric formulas, report columns, or remote sinks.
- Reintroducing Loader/Profile/Generator plugin slots or configurable stage pipelines.
- Moving Protocol wire encoding, authentication, headers, or middleware into Workload Construction.
- Making Online Observation authoritative for adaptive planning or Result Projection.
- Adding compatibility aliases, migrations, fallback resolution, TTL/LRU cleanup, background eviction, or a new
  artifact retention configuration.
- Adding new ports for DuckDB, local filesystem, in-process allocation, or other dependencies with only one
  justified adapter.
- Running real-model, Docker, network, MySQL, or other external E2E as part of the default implementation task.

## Further Notes

- ADR-0052, ADR-0055, ADR-0057, ADR-0061, ADR-0073, and ADR-0077 are implementation constraints, not decisions to
  reopen. This spec closes implementation gaps against those accepted decisions.
- The domain glossary now defines Workload Construction as owning atomic Prepared Workload publication and
  allocation-independent token, Context, Media, and target-compatibility facts; Trial Allocation as owning both
  fixed and adaptive rank semantics; and Execution Plan as the sole preparation artifact lifetime owner.
- The implementation should preserve bounded memory: candidate scans, token facts, rank queries, Arrow batches,
  Media localization, and cleanup diagnostics remain bounded by configured batch, bytes, and concurrency limits.
- Domain glossary and architecture records remain engineering context for the agent implementing this spec and
  should not become user-facing product documentation.
