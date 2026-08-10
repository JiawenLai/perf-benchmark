# Three-stage lifecycle implementation gap map

> Status: planning document. This compares the current implementation with the target design in
> [three_stage_lifecycle_design.md](three_stage_lifecycle_design.md); it does not claim that target types,
> schemas, or interfaces exist yet.

## Current-to-target gaps

| Area | Current implementation | Target design | Required direction |
|---|---|---|---|
| Application lifecycle | `application.__init__.run_benchmark` and `_run_prepared_benchmark` directly coordinate preparation, preflight, execution, projection, reporting, export, and sync | Three async deep interfaces plus a thin ordinary/adaptive Run coordinator | Extract stage interfaces only after their immutable input/output references exist |
| Preparation status | Failed preparation raises and staging is cleaned; no independent persisted Preparation Execution | Every attempt has status, stage, counts, sanitized diagnostics, and produced artifact refs | Add a small payload-free preparation status store before changing payload artifacts |
| Prepared Dataset meaning | `DatasetPipeline.prepare` writes final `workload_units` and `workload_turns`; `PreparedDataset` is already request/session materialized | Prepared Dataset stores complete canonical records plus Workload Candidates and membership, before Selection | Introduce a versioned prepared schema; disposable old prepared caches are invalidated rather than migrated in place |
| Workload construction | `IndependentRequestBuilder` and `ConversationTraceBuilder` build every final unit before Selection | One frozen Workload Construction adapter pairs candidate indexing with selected materialization | Replace the one-shot builder contract and prove independent/conversation pairing invariants |
| Selection interface | Config exposes separate Selector and Orderer Plugin unions; assembly requires one Orderer followed by Selector bindings | One Selection module consumes structured Policy and derived Demand | Replace Plugin seams with a typed policy compiler; preserve deterministic semantics and external-sort bounds |
| Selection quantity | `first.limit`/`historical-earliest.limit` can duplicate `selection.measured_count`; trial assembly separately computes `required_units` | Selection Demand derives total warmup/measured need; policy limit is only an explicit candidate-pool cap | Move ordinary count ownership to Trial Preparation and reject ambiguous duplicate quantity settings |
| Selection placement | `SelectionAssemblyService` selects from already materialized `prepared.workload_units` | Selection runs against lightweight Workload Candidates before heavy materialization | Build candidate facts in Prepared Dataset, then allocate and materialize selected records only |
| Allocation | `TrialAssemblyService.required_units` and `SelectionAllocator` already derive and validate rank demand after Selection | Same demand logic is explicit input to Selection and Allocation must complete before materialization | Reuse the existing allocator rules while moving the materialization edge after successful allocation |
| Token facts | Tokenizer requirement is resolved before DatasetPipeline and token-based selectors read prepared unit columns | Full exact token facts exist only in a separate Candidate Token Index when policy needs them | Split candidate-wide token indexing from selected-only tokenization and version its identity |
| Media | `DatasetPipeline.prepare` localizes normalized media before builder/Selection; Prepared Media Store belongs to Prepared Dataset | Prepared Dataset stores Media Locators; selected materialization creates Media References and a Prepared Workload media store | Add locator/reference types, selected-only acquisition, and Prepared Workload media bounds/identity |
| Prepared Workload | No separate Selection-specific request-ready artifact | One immutable Prepared Workload per Selection, shared by Trials | Add versioned schema, atomic publication, cache policy, leases, and target-capability identity |
| Feed | `SqliteWorkloadFeed` opens Selection DB and attaches Prepared Dataset, then reconstructs request/session payloads | Feed opens only Prepared Workload and an allocated rank window | Change Feed input contract after Prepared Workload exists; retain count/byte bounds and diagnostics |
| Target preflight | Model preflight and diagnostics occur in `run_benchmark` between trial preparation and Run creation | Target Preflight is an explicit bounded Workload Preparation step | Move it behind WorkloadPreparer and persist only sanitized preparation diagnostics |
| Stage concurrency | Coordinator explicitly wraps blocking calls with `run_blocking`/`to_thread` | Each async stage interface owns its bounded workers and cleanup | Move blocking boundaries inward without making SQLite/tokenizer implementations pretend to be async |
| Load completion | Fact ingestion is critical and Trial projection occurs inside `TrialPhaseExecutor`, but application and stage ownership are interleaved | LoadExecutor returns only after facts and terminal states are durable; adaptive coordinator then requests canonical projection | Separate execution output reference from projection invocation while preserving adaptive Trial order |
| Online metrics | Online reducer snapshots and persisted projections coexist | Online Observation is explicitly non-authoritative | Prevent adaptive and formal report decisions from accepting online snapshot types |
| Result projection | Formula versions exist in `metric_samples`/`metric_points`, but there is no first-class Result Projection identity or Projection Execution attempt | Immutable coexisting projections keyed by facts + contract + formula, with attempt status | Add projection identity/execution schema and stop treating mutable Trial projection columns as the sole authority |
| Post-processing | `post_process_executions` reference `run_id`; outbox uniqueness is `(run_id, kind)` | Every report/export/sync execution references a Result Projection identity | Version schema and query interfaces so delivery is projection-specific and retry-independent |
| Result isolation | Reporting mostly queries the result DB, but application results and provenance still carry preparation/runtime objects | ResultProcessor accepts only Persisted Run Facts refs; reports remain valid after preparation cache deletion | Add acceptance tests that remove preparation artifacts before reprojection/export |
| Cache identity | ADR-0048/0050 and current behavior permit best-effort cache identity | Complete versioned dependency identities; unverifiable Prepared Workload dependencies force Run scope | ADR-0052 remains proposed until identity contracts and validation tests exist, then supersedes ADR-0048/0050 |
| Public configuration | TOML currently follows domain sections | Keep domain sections; derive stage-specific typed inputs | Refactor models only where quantity ownership changes; do not add stage wrapper tables |

## Migration order

The target should land as small end-to-end steps, without a long-lived compatibility layer:

1. Add immutable reference and stage-outcome models plus Preparation Execution persistence.
2. Introduce the versioned Prepared Dataset candidate schema and paired Workload Construction interface.
3. Replace Orderer/Selector Plugin seams with Selection Policy + Selection Demand over candidates.
4. Add Candidate Token Index and move media acquisition behind Selection.
5. Add Prepared Workload, move Allocation before materialization, and change Feed to read it exclusively.
6. Extract async WorkloadPreparer and LoadExecutor interfaces; keep the existing Run coordinator behavior passing.
7. Add Projection Execution and Result Projection identities, then point adaptive planning and post-processing at them.
8. Extract ResultProcessor, reduce the Run coordinator to stage orchestration, and update current architecture docs.
9. Remove retired schemas, builder interfaces, selection registries, and stale docs in the same change that removes
   their final caller; disposable prepared/selection caches are invalidated rather than migrated.

Result SQLite schema changes, user-data migration policy, and compatibility with existing result databases require
explicit approval before implementation. This document does not authorize those changes.

## Acceptance evidence

The implementation is not complete until tests demonstrate all of the following:

- an invalid record outside the selected ranks still fails full-scope Prepared Dataset construction;
- a large dataset selecting 1000 candidates materializes only those candidates' final workload and media;
- conversation Selection never returns a partial session and counts sessions rather than turns;
- warmup/measured demand automatically determines Selection size and shortfall fails before materialization;
- token-based Selection creates/reuses an exact Candidate Token Index, while ordinary Selection tokenizes only
  selected candidates when exact counts are otherwise required;
- two Trials sharing one Selection read the same Prepared Workload through different rank windows;
- Workload Feed opens no Prepared Dataset or Selection payload source;
- Target Preflight produces no Logical Request, Attempt, or performance metric;
- a fact-ingestion failure prevents successful Trial/Run completion even after target responses arrived;
- adaptive planning consumes the persisted canonical Trial projection, never Online Observation;
- two formula versions coexist and reproduce their original reports;
- report/export/sync failure leaves completed Run and Result Projection status unchanged;
- reprojection and export succeed after all sensitive preparation artifacts are removed;
- preparation, feed, fact ingestion, projection, and export retain bounded memory/queue behavior;
- artifact identity mismatch always rebuilds or fails explicitly and never guesses equivalence.
