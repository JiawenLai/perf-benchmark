# Canonical Workload Preparation And Session Execution

Status: ready-for-agent
Triage: ready-for-agent

## Problem Statement

The benchmark currently has a partially migrated preparation and execution design. Dataset interpretation,
format conversion, candidate Selection, Prepared Workload materialization, Session scheduling, Turn dispatch,
response handling, and Result Facts are not consistently separated. Legacy SQLite preparation stores and
Selection artifacts still coexist with the intended columnar path. Request and Session workloads also have
competing scheduling concepts even though a single-Turn Request is simply an Execution Sequence with one Turn.

Conversation-shaped data adds further ambiguity. ShareGPT and LooGLE conversations may be replayed as one
request containing the final user Turn and its complete context, or as an ordered multi-Turn Session. SWE
records use `token_name` for explicit Session membership, but each source file is an independent complete Turn
snapshot whose `messages`, `tools`, `tool_choice`, and request controls may change. Actual responses therefore
cannot always be appended to later requests. The engine must not invent a user identity abstraction or infer
Session membership from timestamps, adjacency, or idle gaps.

Large dataset preparation must remain memory-bounded and avoid unnecessary intermediate artifacts. DuckDB and
PyArrow should be used where they materially improve streaming scan, filtering, joins, ordering, validation,
and bounded batch handling; SQLite remains the final Result Facts store only.

## Solution

Define one canonical preparation-to-execution chain:

```text
Resource -> Loader -> Dataset Compatibility Profile -> Canonical Records
  -> Request Projection / Session Membership -> Workload View -> Selection
  -> Prepared Workload -> Trial Allocation -> Workload Feed -> Load Engine
  -> Persisted Run Facts -> Result Processing
```

Dataset preparation, format conversion, and load scheduling are separate boundaries. Loader Plugins handle
physical source access, Dataset Compatibility Profiles handle source-schema normalization and explicit semantic
expansion, and the chassis-owned preparation path constructs immutable canonical data. Workload Views choose
either Request Projection or complete Session candidates without re-running Profile logic. A single unified
Execution Sequence model represents both independent Requests and multi-Turn Sessions. The Load Engine then
uses one scheduling lifecycle for both, with Session-specific admission and next-Turn state where applicable.

The runtime maintains a bounded Active Session Window. Its configured Active Session Capacity is the maximum
of Waiting and Running Sessions together; Running Sessions are limited by the existing concurrency controls.
Completed Sessions release their place and the next allocated Session fills the vacancy while Trial Session
Supply remains. The configured capacity is not a promise when the supply is smaller. If the requested capacity
exceeds the complete dataset Session Population, preparation logs a warning and records the real counts. A
Trial Session Supply Exhaustion Policy chooses whether exhaustion ends the Trial or allows bounded reuse through
the existing allocation cycle; execution never reads unallocated source Sessions to grow supply.

Ready Session Selection is a single scheduling concern for both one-Turn and multi-Turn Sequences. The default
policy is round-robin, with random as the alternative. Session continuation preference is controlled separately
by `session_reselection_probability`; it is evaluated after a successful non-final Turn reaches the ready set.
The existing Turn pacing controls remain authoritative: thinking time, fixed timing, request-rate/open-loop
permits, concurrency, staircase, sinusoidal, and square-wave arrival behavior are not replaced or duplicated by
this feature. A zero reselection probability preserves one continuity preference; a probability of one always
uses the configured ready-selection policy. No ambiguous `session_sample_rate` setting is retained.

Context behavior is explicit. Recorded-snapshot mode sends each prepared Turn exactly as recorded and never
appends the actual response to the next Turn. Live-text-continuation mode is restricted to pure text
user/assistant conversations; only a successful actual assistant text is appended before the next Turn. Retries
do not mutate context. Skip, end-session, and abort actions follow the existing Session Error Policy. SWE uses
recorded-snapshot only; ShareGPT and LooGLE default to recorded-snapshot but may be prepared for live text when
their data satisfies the restrictions.

Preparation uses one immutable Prepared Dataset layout containing canonical records, normalization rejections,
and metadata. Workload candidate query results and Selection are logical relations, not separate published
directories. Prepared Workload is published as `units.parquet`, ordered `turns.arrow`, `metadata.json`, and an
optional media store. DuckDB performs external scans and joins during preparation; Arrow batches and memory
mapping keep memory proportional to configured bounds. Preparation intermediates are deleted after atomic
publication. Candidate Token Index is retained only when Selection has input-token bounds, is stored as a
reusable columnar `facts.parquet` plus `metadata.json`, and follows the Prepared Dataset cache policy. SQLite
is used for final Run, Trial, Session, Logical Request, Attempt, metrics, projections, export, and
synchronization facts only.

## User Stories

1. As a benchmark operator, I want one preparation workflow to produce a frozen Execution Plan, so that Load Execution cannot reinterpret the dataset.
2. As a benchmark operator, I want physical loading, schema normalization, workload construction, Selection, and scheduling to have separate ownership, so that each stage can evolve independently.
3. As a dataset extension author, I want a Loader Plugin to emit bounded Arrow batches, so that large sources do not require full in-memory loading.
4. As a dataset extension author, I want a Dataset Compatibility Profile to own source-field mapping and semantic expansion, so that the engine does not contain dataset-specific rules.
5. As a benchmark operator, I want Profile settings to be strictly validated after Plugin resolution, so that invalid source semantics fail before preparation.
6. As a benchmark operator, I want intentional Profile filters recorded as Normalization Rejections with real counts, so that population changes are visible.
7. As a benchmark operator, I want unexpected parse, schema, identity, or limit failures to terminate preparation, so that bad data is not silently omitted.
8. As a benchmark operator, I want source request identities to be unique, so that records cannot overwrite one another.
9. As a benchmark operator, I want the complete Dataset Selection Scope scanned before Selection, so that unselected invalid data cannot change the meaning of a run.
10. As a benchmark operator, I want the source population count, accepted canonical count, rejection count, Request Projection count, and Session Population count logged, so that I can reconcile every reduction.
11. As a benchmark operator, I want Request View to consume only Profile-declared Request Projection candidates, so that source Session lineage cannot control Request scheduling.
12. As a benchmark operator, I want Session View to consume only Profile-declared Session Membership and authoritative Turn order, so that the engine never infers Sessions from User Key, timestamps, adjacency, or idle gaps.
13. As a benchmark operator, I want the same canonical dataset to support both Request View and Session View, so that I can compare independent-request and conversational replay without re-normalizing the source.
14. As a benchmark operator, I want a multi-Turn conversation to be projected as one final-context Request when using Request View, so that a complete conversation can be measured as one model response.
15. As a benchmark operator, I want a conversation to be prepared as a complete ordered Session when using Session View, so that every Turn is replayed without removing interior Turns.
16. As a benchmark operator, I want one-Turn Requests and multi-Turn Sessions to use one Execution Sequence abstraction, so that scheduling does not fork into incompatible engines.
17. As a benchmark operator, I want one Session to have at most one in-flight Turn, so that Turn order and context updates remain deterministic.
18. As a benchmark operator, I want Session selection to preserve the declared Turn order, so that random or round-robin selection never reorders a conversation.
19. As a benchmark operator, I want complete Session validation before Selection, so that a bad Turn rejects the whole Session rather than silently shortening it.
20. As a benchmark operator, I want `token_name` in SWE data to define Session membership only during Profile preparation, so that the runtime need not know or schedule by User Key.
21. As a benchmark operator, I want SWE source files to remain complete Turn snapshots, so that each Turn can own changing messages, tools, tool choice, and request controls.
22. As a benchmark operator, I want SWE replay to persist actual responses without appending them to later snapshots, so that recorded Agent traces are not misrepresented as live continuation.
23. As a benchmark operator, I want ShareGPT and LooGLE conversations to support both recorded-snapshot and eligible live-text-continuation modes, so that I can choose replay fidelity or dynamic context intentionally.
24. As a benchmark operator, I want live continuation to reject structured tool calls, tool results, or dynamic system injections, so that the engine does not pretend to be a live Agent executor.
25. As a benchmark operator, I want tools to be Turn-scoped and allowed to change between Turns, so that the request shape matches the prepared source snapshot.
26. As a benchmark operator, I want Tool Definitions, Tool Calls, and Tool Results preserved through normalization, so that Protocols can validate provider-specific semantics later.
27. As a benchmark operator, I want Protocol incompatibility discovered before the Trial starts, so that unsupported Turn content does not fail halfway through a Session.
28. As a benchmark operator, I want Active Session Capacity to mean Waiting plus Running Sessions, so that capacity is distinct from in-flight Turn concurrency.
29. As a benchmark operator, I want the Active Session Window to admit at most the configured capacity, so that runtime memory and Session cardinality stay bounded.
30. As a benchmark operator, I want a completed Session to release its active place immediately, so that another allocated Session can enter without waiting for the whole Trial.
31. As a benchmark operator, I want the next Session from Trial Session Supply to replenish a released place, so that the active window stays full while supply remains.
32. As a benchmark operator, I want capacity larger than the dataset Session Population to produce a warning and use the real population count, so that configuration mistakes are visible.
33. As a benchmark operator, I want the Trial Session Supply to be frozen before execution, so that Load Execution cannot expand demand by reading the complete dataset later.
34. As a benchmark operator, I want supply exhaustion to have an explicit stop-or-cycle policy, so that a finite dataset cannot cause an accidental infinite replay.
35. As a benchmark operator, I want replacement Sessions to enter the stable ready order tail, so that round-robin remains deterministic as Sessions complete.
36. As a benchmark operator, I want round-robin to be the default ready selection policy, so that the baseline is fair and consistent across workload kinds.
37. As a benchmark operator, I want random ready selection to derive from the Global Seed, so that stochastic Session order is reproducible.
38. As a benchmark operator, I want `session_reselection_probability` to control continuity preference separately from ready selection, so that Session sampling is not confused with pacing or arrival rate.
39. As a benchmark operator, I want zero probability to preserve one continuity preference and one probability to always return to the configured ready policy, so that the extremes are predictable.
40. As a benchmark operator, I want the probability draw to happen only when a non-final Turn becomes ready after think time, so that thinking does not alter scheduling state prematurely.
41. As a benchmark operator, I want thinking time to delay the next Turn without releasing Session identity or changing context, so that existing pacing semantics remain intact.
42. As a benchmark operator, I want request-rate permits to be consumed per dispatched Turn Logical Request, so that multi-Turn Sessions do not consume one permit for their entire lifetime.
43. As a benchmark operator, I want concurrency limits to bound in-flight Turns independently of Active Session Capacity, so that Session admission and request execution can be tuned separately.
44. As a benchmark operator, I want fixed, request-rate, historical, staircase, sinusoidal, and square-wave timing controls to remain under the existing Turn scheduling implementation, so that this feature does not introduce a second pacing system.
45. As a benchmark operator, I want retries to keep the same Logical Request and context while creating a new Attempt, so that retry facts remain auditable.
46. As a benchmark operator, I want skip-turn to advance through existing think-time rules without inventing an assistant message, so that failed Turns do not corrupt live context.
47. As a benchmark operator, I want final Turn completion to remove the Session from the active window, so that exhausted Sessions cannot be sampled again.
48. As a benchmark operator, I want one Prepared Workload to be readable without reopening Profile, raw sources, Selection, or source datasets, so that execution is isolated from preparation.
49. As a benchmark operator, I want Workload Feed reads to be bounded by prefetch units and bytes, so that runtime memory does not scale with total workload size.
50. As a benchmark operator, I want ordered Turns read by stable Arrow position, so that runtime does not issue one DuckDB query per Turn.
51. As a benchmark operator, I want Selection to materialize only selected candidates, so that media localization, protocol checks, and expensive request construction do not run for discarded data.
52. As a benchmark operator, I want Selection to record policy identity, demand, eligible count, selected count, and selected identity hash, so that candidate reduction is auditable.
53. As a benchmark operator, I want Selection to avoid a separate published Selection artifact, so that the same candidate identities are not duplicated on disk.
54. As a benchmark operator, I want Candidate Token Index creation only when input-token bounds are configured, so that ordinary Selection never invokes a tokenizer unnecessarily.
55. As a benchmark operator, I want Historical Prompt Tokens and existing Prepared Input Token Count reused before current tokenization, so that expensive token work is minimized.
56. As a benchmark operator, I want missing Selection Input Token Counts computed by the resolved current tokenizer in bounded batches, so that exact token filtering remains possible for large sources.
57. As a benchmark operator, I want Candidate Token Index facts stored in columnar form and joined by DuckDB, so that token filtering does not require SQLite point queries or Python row updates.
58. As a benchmark operator, I want Candidate Token Index identity to include Prepared Dataset, token contract, and tokenizer identity/version, so that incompatible token facts are never reused.
59. As a benchmark operator, I want Candidate Token Index to follow Prepared Dataset `reuse` or `run-scoped` cleanup, so that reusable artifacts do not become an unmanaged global cache.
60. As a benchmark operator, I want only final Result Facts persisted in SQLite, so that preparation does not create large relational intermediates.
61. As a benchmark operator, I want DuckDB to perform external scan, ordering, filtering, grouping, joins, and uniqueness checks, so that large preparation remains performant and bounded.
62. As a benchmark operator, I want PyArrow batches and Arrow IPC to handle bounded transfer and ordered Turn access, so that preparation and execution avoid full Python materialization.
63. As a benchmark operator, I want temporary DuckDB, Arrow, token spool, and staging files deleted after success or failure, so that disk usage remains proportional to published artifacts.
64. As a benchmark operator, I want preparation metadata and rejection diagnostics to retain counts without retaining payloads, so that auditability does not leak prompts or responses.
65. As a benchmark operator, I want final Run, Trial, Session, Logical Request, Attempt, metric, projection, export, and synchronization facts persisted, so that Result Processing can reproject without reopening workload artifacts.
66. As a benchmark operator, I want obsolete SQLite preparation stores, Selection artifact identities, UserIdleGap inference, and compatibility fallbacks removed, so that one canonical architecture remains.

## Implementation Decisions

- The highest integration seam is `WorkloadPreparer.prepare` returning a frozen Execution Plan. The plan contains Prepared Dataset, Selection metadata, Prepared Workload, Trial Allocation, scheduling contracts, and Feed Plans. Load Execution consumes these identities without reconstructing preparation or plugin graphs.
- Preparation remains a closed lifecycle of Dataset Loading, Profile normalization, Workload Construction, Workload View, Selection, Allocation, materialization, and publication. Dataset Loading and Dataset Compatibility Profile remain replaceable Slots where already established; construction, Selection mechanics, Allocation, media localization, and scheduling remain chassis-owned modules.
- Canonical records are the shared source for Request View and Session View. Request View uses only explicit Request Projection. Session View uses only explicit Session Membership and authoritative Turn order. User Key or `token_name` may be retained as source/Selection facts, but the engine schedules Session and Request identities, not users.
- ShareGPT/LooGLE Profiles explicitly emit both the canonical records and the relation needed for either one final-context Request Projection or a complete multi-Turn Session. The engine never derives one relation from the other.
- SWE Profile maps `token_name` to Session Membership and `created` to Turn order. Each source file is a complete Turn snapshot. Snapshot-owned `messages`, `tools`, `tool_choice`, and controls are immutable and may vary by Turn. SWE supports only recorded-snapshot context.
- Context mode is part of Prepared Workload identity and scheduling facts. Recorded-snapshot sends each Turn's complete recorded prefix; live-text-continuation is limited to pure text user/assistant data and appends only successful actual assistant text.
- One Execution Sequence type represents an independent Request as one Turn and a Session as multiple ordered Turns. The unified Load Engine owns one dispatch lifecycle; Session-specific state tracks current Turn, context state, think timers, retry state, and completion.
- Active Session Capacity bounds Waiting plus Running Sessions. Running Sessions are also bounded by existing in-flight concurrency. Completed Sessions are removed and replenished from frozen Trial Session Supply until supply exhaustion.
- Exhaustion is explicit. Preparation records complete Dataset Session Population, Executable Session Population, Selection counts, and Trial Session Supply. If configured capacity exceeds the dataset population, preparation logs a warning; runtime uses the available count. `stop` ends when supply is exhausted; `cycle` reuses the frozen selected rank pool according to existing allocation semantics.
- Ready Session Selection has one Slot with `round-robin` and `random` policies; round-robin is default and random uses an isolated Global Seed stream. `session_reselection_probability` is separate from ready selection and is evaluated only after a successful non-final Turn re-enters ready state.
- Existing pacing and arrival behavior is retained: thinking time, fixed timing, request-rate permits, concurrency, staircase, sinusoidal, and square-wave controls remain Turn scheduling policies. No new pacing configuration or ambiguous `session_sample_rate` is introduced.
- Preparation publishes a minimal immutable Prepared Dataset containing `canonical_records.parquet`, `normalization_rejections.parquet`, and `metadata.json`. Request Projection and Session Membership are logical relations; current scalar cardinalities may be stored in canonical columns rather than additional candidate artifacts.
- Selection is a logical stage. DuckDB queries canonical records and profile-declared relations, and selected candidate rank/identity is written once into Prepared Workload `units.parquet`. No independent Selection directory, `items.parquet`, `selection_store_uri`, or Selection artifact identity is published.
- Prepared Workload contains `units.parquet`, ordered `turns.arrow`, `metadata.json`, and optional `media/`. It is directly staged with bounded Arrow writes. Runtime uses bounded Feed batches and memory-mapped positional Turn reads; it never performs per-Turn DuckDB queries.
- Candidate Token Index is optional and created only for exact input-token Selection. It is a reusable columnar `facts.parquet` plus `metadata.json`; it reuses source facts, tokenizes missing values in bounded batches, is joined in DuckDB, and has identity including Prepared Dataset, token contract, and tokenizer identity/version.
- Candidate Token Index is private to the Prepared Dataset cache scope. `reuse` retains it with the Prepared Dataset; `run-scoped` removes it with the Prepared Dataset. No TTL, LRU, background eviction, or fallback is added. Identity mismatch causes atomic replacement.
- Preparation uses DuckDB for external scans, deterministic ordering, filtering, joins, quota evaluation, and uniqueness validation. PyArrow provides bounded batches and Arrow IPC. Temporary DuckDB databases, Arrow staging, token spools, and intermediate files are deleted after publication or failure.
- SQLite is restricted to final Result Facts persistence: Run, Trial, Session, Logical Request, Attempt, metrics, projections, exports, synchronization facts, and diagnostics needed by Result Processing. No preparation or Selection intermediate uses SQLite.
- Population diagnostics must log actual source, accepted, rejected, Request Projection, Source Session Population, Executable Session Population, eligible, selected, and Trial Session Supply counts whenever filtering or Selection changes the population.
- Old behavior is removed directly. No backward-compatible aliases, migration layer, fallback source interpretation, legacy Selection artifact, UserIdleGap inference, or parallel request/session scheduler is retained.

## Testing Decisions

- End-to-end acceptance uses `WorkloadPreparer.prepare` and the unified Load Engine. Tests assert published artifact identities, population counts, scheduling outcomes, context behavior, and final facts, not private helper call counts.
- Profile tests cover ShareGPT, LooGLE, and SWE normalization, explicit Session Membership, Request Projection, Turn order, source rejection counts, and tools that change between Turns.
- Workload View tests prove Request View never consumes Source Session Population and Session View never consumes Request Projection. They cover one conversation as one final-context Request and as a complete Session.
- Context tests cover recorded snapshots, live text continuation, successful response append, retry immutability, skip behavior, final completion, and rejection of structured tools in live mode.
- Session lifecycle tests cover Active Session Capacity, Waiting plus Running accounting, replacement after completion, supply exhaustion stop/cycle, M greater than dataset population warning, round-robin, random reproducibility, reselection probability extremes, and stable replacement order.
- Scheduling tests reuse existing unified Trial loop seams to verify thinking time, request-rate permits per Turn, in-flight concurrency, fixed/open-loop timing, retries, and same-tick ordering. No new pacing implementation is tested because none is introduced.
- Preparation storage tests cover bounded DuckDB/Arrow processing, atomic publication, temporary artifact cleanup, canonical identity uniqueness, no SQLite preparation path, and memory behavior on large datasets.
- Candidate Token Index tests cover no-index behavior without token bounds, source-fact reuse, bounded tokenizer computation for missing facts, DuckDB range filtering, identity mismatch replacement, cache-policy cleanup, and no point-query API.
- Prepared Workload tests cover `units.parquet` and `turns.arrow` identity/order, memory-mapped Turn access, selected-only materialization, media localization, and runtime refusal to reopen raw sources or preparation stores.
- Result tests cover final SQLite facts for Run, Trial, Session, Logical Request, Attempt, metrics, projections, exports, and diagnostics, including selection and population provenance without Selection artifact identity.
- CLI/configuration tests cover strict Profile and scheduling settings, `ready_selection`, `session_reselection_probability`, Active Session Capacity, exhaustion policy, `reuse`/`run-scoped`, removed legacy fields, and warning/error messages with real counts.
- Large-data tests measure bounded RSS, bounded disk staging, deterministic output under repeated runs, and no event-loop blocking from DuckDB, Arrow, tokenizer, or source scanning. Real model/network E2E remains outside the local acceptance gate.

## Out of Scope

- Adding a new pacing model, thinking-time distribution, request-rate algorithm, staircase/sinusoidal/square-wave implementation, or separate request scheduler.
- Treating User Key as a runtime user identity, adding a user registry, or scheduling by dataset user identifiers.
- Inferring Session Membership from timestamps, adjacency, idle gaps, filenames, or loader completion order.
- Dynamically executing Agent tools, interpreting tool calls, or simulating provider-side tool execution during SWE replay.
- Appending recorded assistant responses to recorded snapshots or substituting recorded responses for missing live outputs.
- Persisting complete candidate, Request Projection, Session Population, or Selection copies as additional artifacts when canonical columns and logical relations suffice.
- Using DuckDB or PyArrow merely for indirection where direct bounded Arrow writes are sufficient.
- Introducing a generic artifact registry, metadata database, TTL/LRU cache, background cleanup service, migration layer, compatibility alias, or fallback behavior.
- Changing final Result Facts metric formulas, report semantics, target Protocol behavior, or external AI Gateway integration beyond the identities and provenance required by this feature.

## Further Notes

The implementation should proceed from one minimal end-to-end path: explicit Profile normalization to one
Execution Sequence, one Selection, one Prepared Workload, and one Trial through the unified Load Engine. Once
that path is verified, add Request View/Session View alternatives, context modes, Session replenishment, and
columnar optimization behind the already-defined seams. Every rejected or reduced population must be visible
in preparation diagnostics and logs with real counts. Public `docs/` remains user-facing documentation; this
specification and the ADRs under `.agents/domain/` are internal engineering material.
