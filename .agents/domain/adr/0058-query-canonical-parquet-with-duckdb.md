---
status: accepted
---

# Use columnar storage throughout workload preparation

Dataset loading uses DuckDB to scan supported physical source files into Arrow batches, after which the
selected Profile performs the only raw-to-canonical normalization. Workload Construction and Selection query
the Selection-independent Parquet Prepared Dataset with DuckDB. Selection never queries raw source fields,
reruns a Profile, or uses the Prepared SQLite layout, preserving the semantic seam while avoiding Python row
materialization and using DuckDB for columnar filtering, ordering, quotas, and demand limiting.

The Prepared Dataset is one immutable directory containing `canonical_records.parquet`,
`normalization_rejections.parquet`, and `metadata.json`. Canonical nested values remain typed Arrow columns
rather than opaque row JSON. Profile-produced Session Membership and Request Projection remain distinct domain
relations, but their current one-membership-per-record and at-most-one-projection-per-record cardinalities are
stored as scalar columns on canonical records. DuckDB column pruning lets each Workload View query only those
facts without scanning nested request payloads.

Workload View candidates are query results, not another persisted artifact. Request View filters declared
Request Projection identities; Session View groups declared Session identities and orders their Turn ordinals.
The system does not publish `workload_candidates.parquet`, `candidate_records.parquet`, or a View Candidate
directory. Selection freezes the chosen candidate identities and rank, and Prepared Workload later materializes
only those selected candidates from canonical records.

Selection is a logical stage and identity rather than a separately published data artifact. DuckDB holds its
ordered candidate relation only while materializing Prepared Workload; `units.parquet` then stores each selected
candidate identity and Prepared Workload Rank exactly once. Prepared Workload metadata retains Selection ID,
Policy, Demand, selected count, and selected identity hash. Trial Allocation reads ranks from Prepared Workload,
and the final Result Facts retain the required Selection provenance. Allocation ID hashes are computed by reading
the selected rank ranges from the final `units.parquet`; cycle allocation takes its modulo over that file's unit
count. The temporary relation is deleted after atomic Prepared Workload publication or failure, and there is no
`Selection/items.parquet`, `selection_store_uri`, or `selection_artifact_identity`.

This storage rule applies to the complete workload path rather than only Selection. Source path ordering,
normalization rejection collection, canonical identity validation, Workload Construction, empirical-model
sampling, generated-token spooling, Candidate Token Index, Selection quota evaluation, and Prepared Workload
materialization use bounded Arrow batches, DuckDB external operators, and immutable Parquet artifacts as
appropriate. Temporary DuckDB databases may provide spill space while a preparation operation is running, but
they are implementation scratch space rather than published artifacts and are deleted after the operation.
Prepared Workload staging writes columnar batches directly and does not first build a SQLite database.
Because its Unit and Turn rows are already ordered and validated, this staging path writes `units.parquet` and
an ordered Arrow IPC `turns.arrow` stream directly; it does not introduce DuckDB merely to relay rows into their
final files. The published Turn relation is an Arrow IPC file, not a Parquet relation: its stable row order
permits memory-mapped positional reads by the runtime Feed.

Candidate Token Index is a reusable columnar artifact containing `facts.parquet` and `metadata.json`. Its
facts are written in bounded batches, and Selection joins the Parquet relation directly in DuckDB for token
range filtering. The artifact does not expose a per-candidate database lookup API, and Selection does not copy
its rows through Python into update statements. Identity, tokenizer contract, and candidate count remain small
metadata facts rather than columns duplicated on every candidate.

Preparation Journal keeps only its bounded diagnostic sample in memory. Complete Normalization Rejection facts
are appended in bounded Arrow batches to a temporary Parquet file, which becomes the Prepared Dataset's
`normalization_rejections.parquet` during atomic publication. Rejection collection does not introduce DuckDB or
a second persistent artifact, and both successful publication and failed preparation close and clean up the
temporary writer deterministically.

Canonical `source_request_id` uniqueness is validated as an invariant of the staged
`canonical_records.parquet`. After bounded publication, DuckDB scans only that identity column and rejects the
artifact if any grouped count exceeds one. Normalization does not maintain a per-record identity database, and
Workload Construction does not inherit responsibility for this Canonical Dataset invariant.

Workload Construction queries only Profile-declared Request Projection and Session Membership relations. The
retired `UserIdleGapPartition` and its `user_key + timestamp` inference path are deleted rather than translated
from SQLite to DuckDB. A source that needs idle-gap semantics must express the resulting explicit Session
Membership through its Dataset Profile before generic construction begins.

Empirical Workload Model construction queries bounded archetype samples directly from
`canonical_records.parquet`. Request samples follow declared Request Projections; Session samples follow
declared Session Membership and Turn order. DuckDB returns Arrow batches for at most the configured sample and
per-archetype Turn bounds, after which the bounded model remains in memory. Empirical preparation creates no
additional spool or persistent data artifact.

Text-token random generation has one justified task-local intermediate: tokenizer output is appended as raw
`int64` values to a temporary file, and generation workers share it through read-only NumPy memory maps for
constant-time contiguous window slices. This file carries no relational index or metadata, is not a published
artifact, and is deleted after the bounded process pool completes or fails. DuckDB and Parquet are not used for
this random-access hot path.

Every Generation Mode writes its final Canonical Records as bounded Arrow batches directly into the final
Prepared Dataset staging directory. Tokenizer-random does not round-trip records through JSONL. Text-token and
empirical generation do not publish a second source Prepared Dataset: source normalization feeds only the
task-local token map or bounded model state required by that algorithm, and all supporting state is removed when
final Prepared Dataset publication succeeds or fails.

Recursive source-directory discovery uses one streaming path-ordering implementation: `os.scandir` supplies
paths to a temporary DuckDB relation, DuckDB performs the complete deterministic numeric-name and relative-path
ordering, and the loader consumes ordered results in batches before the temporary relation is deleted. The
implementation does not switch between an in-memory sorter and DuckDB based on input size.

Load Execution does not query DuckDB for each dispatch. Workload Feed reads `units.parquet` in bounded Arrow
batches, while Active Session Window, Ready Session Selection, timers, permits, and in-flight state remain
bounded in-memory runtime structures. Session Turn templates are read from the memory-mapped `turns.arrow`
file by positional offset; the runtime keeps only each Active Session's sequence offset, next ordinal, and
current Turn. It does not issue a per-Turn DuckDB point query or load every Turn of every Active Session into
memory. This keeps data volume proportional to configured runtime bounds rather than the complete Prepared
Workload.

Preparation and execution memory settings are separate lifecycle bounds. `memory_budget_mb` governs Dataset
Loading, Profile Arrow batches, preparation DuckDB operators and spill, generation workers, and Parquet writing.
`prefetch_mb` and `prefetch_units` govern the Load Execution Workload Feed and its reader batches; Active Session
Capacity and in-flight concurrency provide their own runtime cardinality bounds. The system does not reserve a
SQLite cache inside either budget, add preparation and runtime budgets together, or introduce another reader
memory setting.

SQLite is restricted to the Result Facts persistence context: final Run, Trial, Session, Logical Request,
Attempt, metric, projection, export, and synchronization facts produced by a test. Preparation caches,
preparation execution records, indexes, journals, staging stores, and other workload intermediates must not use
SQLite. Low-volume operational metadata that is not naturally relational is published as atomic versioned
metadata files rather than being forced into Parquet or DuckDB. In particular, each Preparation Execution uses
one atomic JSON state file; it does not introduce a metadata database, query layer, or generic registry.

Architecture and lifecycle diagrams must preserve this boundary explicitly: Prepared Dataset and Prepared
Workload are Parquet/Arrow artifacts queried with DuckDB, never a "Prepared SQLite" database. Any SQLite node
in those diagrams denotes Result Facts only.
