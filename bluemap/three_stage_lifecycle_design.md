# Three-stage benchmark lifecycle target design

> Status: target design, not current implementation. The current-to-target differences are listed in
> [three_stage_implementation_gap.md](three_stage_implementation_gap.md). ADR-0051 through ADR-0053 remain
> proposed until the corresponding implementation and acceptance tests land.

## Top-level model

The benchmark has three lifecycle responsibilities:

1. **Workload Preparation** turns declared intent and source data into an immutable Execution Plan.
2. **Load Execution** performs benchmark Attempts and durably emits Persisted Run Facts.
3. **Result Processing** derives versioned Result Projections and delivers identified outputs.

They are application-level deep modules. Existing packages continue to own reusable capabilities:
`datasets` prepares data, `engine` schedules load, `protocols` owns wire behavior, `results` persists facts
and derives projections, and `application` remains the only composition root.

```mermaid
flowchart LR
    CONFIG["EffectiveConfig"] --> PREP["WorkloadPreparer"]
    PREP --> PLAN["Execution Plan"]
    PLAN --> EXEC["LoadExecutor"]
    EXEC --> FACTS[("Persisted Run Facts")]
    FACTS --> PROCESS["ResultProcessor"]
    PROCESS --> PROJECTION[("Result Projection")]
    PROJECTION --> POST["Post-process Execution"]
    PROJECTION -. "adaptive Trial evidence" .-> EXEC
```

The adaptive edge does not merge stage ownership. It means a Run can execute one Trial, project its complete
persisted facts, and then ask the frozen adaptive plan for the next Trial.

## Stage interfaces

The application interfaces are asynchronous even when an implementation uses bounded blocking workers:

```text
WorkloadPreparer.prepare(PreparationIntent) -> ExecutionPlanRef
  raises PreparationFailed(preparation_execution_id, stage, diagnostic_ref)

LoadExecutor.execute(ExecutionPlanRef) -> PersistedRunFactsRef
  raises LoadExecutionFailed(run_id, terminal_status, facts_ref)

ResultProcessor.project(PersistedRunFactsRef, ProjectionContract) -> ResultProjectionRef
  raises ResultProcessingFailed(projection_execution_id, diagnostic_ref)
```

Each success returns one immutable reference. Partial artifacts are never returned as success. Each stage owns
its bounded workers, cancellation, cleanup, persistence transaction, and sanitized error translation; the Run
coordinator only connects stage interfaces.

Public TOML remains organized by domain intent (`target`, `dataset`, `selection`, `trials`, `quality`, and
`results`). Strict typed projections of EffectiveConfig form Preparation Intent, Execution Plan, and Projection
Contract; stages do not reinterpret raw TOML. There is no separate `[workload]` or `[traffic]` table: Trial
configuration owns runtime scheduling.

The target Trial and Allocation contract has one TOML surface for every Run:

```toml
[trials]
kind = "closed-loop"
concurrencies = [2, 4, 8]
repetitions = 3
measured_candidates_count = "x10"
max_duration = "1m"

[trials.allocation]
points = "reuse"
repetitions = "disjoint"
on_exhaustion = "cycle"
```

The Allocation defaults are Point `reuse`, Repetition `disjoint`, and Pool exhaustion `cycle`. Candidate Demand
is either one positive integer or one quoted concurrency multiplier such as `"x10"`; it is not configured under
Selection and has no per-Point list form. Adaptive SLO search uses the same Allocation table rather than an
SLO-specific override.

There is no separate `single` or `sweep` Trial Planner kind. Trial `kind` instead selects one real scheduling
contract: `closed-loop` replenishes a slot only after completion, `open-loop` creates arrivals at a required
finite positive `request_rate`, and `historical` derives arrivals from Candidate Historical Starts with a
positive `time_scale`. A one-element `concurrencies` list declares one Sweep Point, while a longer list declares
multiple Points; both support the same Candidate Demand and Allocation semantics.

`trials.concurrencies` is the only authority for maximum in-flight request Points under all three scheduling
contracts. A positive integer is the ergonomic one-Point form and normalizes to a one-element sequence, so
`concurrencies = 8` and `concurrencies = [8]` have identical meaning; a longer list retains its declared order.
Open-loop and historical Trials may instead use the scalar `concurrencies = "unlimited"`, meaning that the
finite complete Trial Allocation is the only request-count bound and no additional in-flight cap is imposed.
Both scheduling kinds require `concurrencies` to be exactly one scalar positive integer or `"unlimited"`;
every list form is invalid because their concurrency is a safety cap rather than a Sweep axis. `"unlimited"`
is invalid for closed-loop or with a concurrency-multiplied Candidate Demand such as `"x10"`.

`repetitions` defaults to one and is both the number of Trials planned for each Point and the number of valid
Trials required for that Point to qualify. There is no `min_valid_repetitions`: an invalid Trial retains its
facts but makes the Point unqualified, and adaptive SLO search cannot infer another Point from partial
repetition evidence.

Fixed and adaptive planning also require no `mode` discriminator. Without a `[trials.slo]` table, the declared
concurrencies are the complete fixed Point list. The table's presence turns the same values into ordered SLO
Seed Points and enables adaptive search:

```toml
[trials.slo]
method = "interpolated"
concurrency_tolerance = 1
```

`method` defaults to `interpolated`; `binary` is the explicit alternative. There is no `search_method` alias.
SLO evaluation and interpolation use each quality criterion's declared threshold exactly; there is no
`threshold_tolerance_pct` field or implicit threshold adjustment. `[trials.slo]` may accompany any scheduling
kind when `concurrencies` is numeric; for open-loop and historical scheduling, a cap that cannot create a
pass/fail bracket simply ends with the no-bracket diagnostic rather than being treated as a configuration error.

Sweep termination is deterministic. Without SLO or a stop criterion, all declared Points execute. An adaptive
Sweep evaluates seed Points in order until it forms a pass/fail bracket, then completes the tolerance-bounded
search without evaluating later seeds; if no bracket forms, it stops after the seed list and emits a diagnostic.
An optional stop criterion may end seed expansion before a bracket exists, but never interrupts an existing
bracket search. Hard failures such as client health, `max_duration`, or Pool `fail` always take precedence.

SLO and stop conditions use the same typed criterion structure. Each criterion set is an implicit AND, and a
canonical metric may appear at most once within that set; asking for both `ttft.p90` and `ttft.mean` in one set
is invalid. The SLO and stop sets are independent, so the same metric may use different statistics in the two
purposes. Metric Catalog validation runs before preparation and reports the allowed metric/statistic pairs when
configuration is invalid.

For example:

```toml
[[trials.slo.criteria]]
metric = "ttft"
statistic = "p95"
operator = "<="
threshold = "10s"

[[trials.slo.criteria]]
metric = "decode_throughput"
statistic = "am"
operator = ">="
threshold = 10

[[trials.stop.criteria]]
metric = "ttft"
statistic = "p90"
operator = "<="
threshold = "1.5s"

[[trials.stop.criteria]]
metric = "decode_throughput"
statistic = "am"
operator = ">="
threshold = 20
```

Metric and statistic names normalize by trim plus case-folding; threshold units normalize through the metric's
Catalog definition. Time thresholds use quoted unit literals such as `"10s"` or `"100ms"`, while throughput
and count thresholds use typed numeric values; a unit incompatible with the selected metric fails before
preparation. The Metric Catalog currently exposes the following canonical metrics and statistic sets:

- `ttft`, `itl`, and `e2el`: `mean`, `median`, `min`, `max`, `p90`, `p95`, `p99`;
- `decode_throughput`: `am` (arithmetic mean), `hm` (harmonic mean), `twm` (token-weighted mean),
  `tm` (two-sided 10% truncated mean), `median`, `min`, `max`, `p90`, `p95`, `p99`;
- `tpot`: `am`, `twm`, `tm`, `median`, `min`, `max`, `p90`, `p95`, `p99`; it does not support `hm`.

`mean` is the canonical arithmetic mean only for metrics whose sole mean is `ttft`, `itl`, or `e2el`.
`am` is the canonical arithmetic mean for `tpot` and `decode_throughput`, where other mean families exist;
`mean` and `am` are not aliases. `avg` is invalid rather than an alias. A metric cannot use a statistic absent
from its Catalog entry. The canonical result identity remains lowercase and keeps metric and statistic as
separate fields.

Enum-like configuration strings are normalized by trimming surrounding whitespace and case-folding before
validation, duplicate detection, persistence, and dispatch. This applies to values such as scheduling kinds,
metric names, statistics, operators, and policy names; arbitrary values such as URLs, filesystem paths, model
identifiers, source field names, header values, and free-form metadata retain their declared case.

The target schema deletes duplicate legacy authorities rather than accepting aliases or compatibility fields:

- the entire `[workload]` configuration table and any proposed `[traffic]` table;
- Selection-level measured counts, multipliers, allocation modes, Orderer bindings, and Selector lists;
- old Trial Planner kinds `single`/`sweep`, `mode`, `search_method`, `threshold_tolerance_pct`,
  `min_valid_repetitions`, and flat repetition-allocation fields.

Their sole replacements are the scheduling `trials.kind`, `trials.concurrencies`, `trials.max_duration`, the
top-level global seed, `trials.measured_candidates_count`, the fixed Selection Policy, `[trials.allocation]`,
and `[trials.slo]`.

## Artifact lineage

```mermaid
flowchart LR
    SOURCE["Dataset Artifact or Generation Mode"] --> RECORDS["Canonical Workload Records"]
    RECORDS --> DATASET[("Prepared Dataset")]
    DATASET --> CANDIDATES["Workload Candidates"]
    DATASET -. "when policy needs exact tokens" .-> TOKENS[("Candidate Token Index")]
    CANDIDATES --> SELECT["Selection Module"]
    TOKENS --> SELECT
    POLICY["Selection Policy"] --> SELECT
    DEMAND["Selection Demand"] --> SELECT
    SELECT --> SELECTION[("Selection")]
    SELECTION --> ALLOCATION["Trial Allocation"]
    ALLOCATION --> MATERIALIZE["Workload Construction.materialize"]
    DATASET --> MATERIALIZE
    MATERIALIZE --> WORKLOAD[("Prepared Workload")]
    WORKLOAD --> PLAN["Execution Plan"]
```

The identities answer different questions:

| Artifact | Question answered | Payload |
|---|---|---|
| Prepared Dataset | What did the complete declared source mean canonically? | Complete canonical records |
| Candidate Token Index | What are exact current-tokenizer lengths for all candidates? | Candidate ID and count only |
| Selection | Which candidates and ranks were chosen, under which policy and demand? | IDs, ranks, manifest, hash |
| Prepared Workload | What request-ready workload was materialized for this Selection? | Selected inputs and media refs |
| Execution Plan | How will Trials consume the prepared workload? | Plans, allocations, bindings, no wire body |
| Persisted Run Facts | What occurred during execution? | Payload-free execution facts |
| Result Projection | What did one versioned formula contract derive? | Metrics, quality, aggregates |

## Workload Preparation lifecycle

```mermaid
flowchart TD
    INTENT["Validated Preparation Intent"] --> BEGIN["Start Preparation Execution"]
    BEGIN --> FREEZE["Freeze routes, bindings, and contracts"]
    FREEZE --> TRIALS["Trial descriptions + warmup + Selection Demand"]
    TRIALS --> DATASET["Prepare or reuse Prepared Dataset"]
    DATASET --> PREFLIGHT["Target Preflight when required"]
    PREFLIGHT --> TOKEN_NEED{"Selection needs exact token facts?"}
    TOKEN_NEED -->|yes| TOKEN_INDEX["Prepare or reuse Candidate Token Index"]
    TOKEN_NEED -->|no| SELECT
    TOKEN_INDEX --> SELECT["Apply Selection Policy + Demand"]
    SELECT --> ALLOCATE["Freeze Trial Allocation; fail on shortfall"]
    ALLOCATE --> MATERIALIZE["Materialize selected candidates only"]
    MATERIALIZE --> VALIDATE["Localize media + target capability validation"]
    VALIDATE --> WORKLOAD[("Prepared Workload")]
    WORKLOAD --> PLAN["Freeze Feed Plans + Execution Plan"]
    PLAN --> COMPLETE["Complete Preparation Execution"]
```

Prepared Dataset construction remains strict over the complete Dataset Selection Scope:

- every source record is loaded and authoritatively normalized;
- every independent request or whole conversation receives a Workload Candidate identity;
- conversation membership and turn order are fixed before Selection;
- complete canonical payload is stored so later work never reopens or reinterprets the source;
- an invalid unselected record still fails preparation.

Selection is one deep module, not separate Orderer and Selector Plugin seams. Selection Policy declares
predicates, order, quotas, deterministic seeds, and an optional explicit candidate-pool cap. Selection Demand
is derived from Trial, warmup, concurrency multiplier, and reuse/disjoint rules. The implementation may fuse
logical clauses into streaming early-stop, top-K, external sort, or SQL window queries without changing policy
semantics. Ordinary measured quantity is not duplicated as a policy `limit`.

Workload Construction is one frozen adapter with paired operations:

```text
index(canonical records) -> candidate identities, membership, selection facts
materialize(prepared dataset, selection) -> prepared request/session/turn inputs
```

Independent and conversation adapters cannot be mixed across the two operations. Allocation precedes heavy
materialization so a shortfall fails before media download, selected-only tokenization, or request construction.
One Prepared Workload is materialized per Selection and shared read-only by all of its Trials.

### Demand-driven work

Canonical validation is full-scope; target-dependent work is selected-scope unless Selection needs the fact:

| Work | Scope |
|---|---|
| Source decoding, schema validation, normalization | Complete Dataset Selection Scope |
| Candidate identity, conversation membership, selection facts | Complete candidate universe |
| Exact token count used by Selection Policy | Complete Candidate Token Index |
| Exact token count not used by Selection | Selected candidates only |
| Media source-reference validation | Complete canonical record set |
| Media acquisition, hash, bounds, Protocol capability | Selected candidates only |
| Complete request/session/turn materialization | Selected candidates only |

Canonical records contain immutable Media Locators. Workload materialization converts selected locators into
verified local Media References owned by the Prepared Workload's Prepared Media Store. Protocols consume only
Media References and never download media during Load Execution.

Target Preflight is a bounded preparation exchange for authoritative model identity, health, capabilities, or
diagnostics. It creates no Logical Request or Attempt and is excluded from benchmark facts. Its exact location is
dependency-driven within the fixed lifecycle: before a target tokenizer is required for Selection, otherwise no
later than selected workload capability validation.

## Load Execution lifecycle

```mermaid
flowchart TD
    PLAN["Execution Plan"] --> RUN["Create Run identity + running state"]
    RUN --> CLIENT["Build Protocol client from runtime credentials"]
    CLIENT --> TRIAL["Persist issued Trial plan + allocation"]
    TRIAL --> FEED["Open Trial-scoped Workload Feed"]
    FEED --> INGEST["Start bounded fact ingestion"]
    INGEST --> WARMUP{"Warmup enabled?"}
    WARMUP -->|yes| WARM["Execute warmup rank window"]
    WARMUP -->|no| MEASURED
    WARM --> MEASURED["Execute measured rank window"]
    MEASURED --> DRAIN["Stop admission + drain/settle terminal states"]
    DRAIN --> CLOSE["Close streams and Feed; drain fact queue"]
    CLOSE --> COMMIT["Commit Trial terminal state"]
    COMMIT --> ADAPTIVE{"Adaptive next point?"}
    ADAPTIVE -->|yes| PROJECTION["Canonical Trial Result Projection"]
    PROJECTION --> TRIAL
    ADAPTIVE -->|no| RUN_END["Commit Run terminal completeness state"]
    RUN_END --> FACTS[("Persisted Run Facts")]
```

Feed Plan is immutable preparation output. Workload Feed is live Trial state and belongs to Load Execution; it
reads only Prepared Workload plus an allocated rank window. It owns the read-only cursor, bounded prefetch queue,
worker, backpressure, cycle/exhaustion state, and starvation diagnostics. It performs no normalization, Selection,
media acquisition, or Protocol compatibility guessing.

Protocol wire encoding happens at dispatch. Credentials, authorization headers, complete request bodies, prompt
text, response bodies, and media bytes are not persisted. Online Observation may show in-progress counters and
latency trends but is non-authoritative. Load Execution succeeds only after the fact queue is drained and all
Trial and Run terminal states are durable; persistence failure is execution failure even if target responses were
received. An interrupted Run keeps partial audit facts and is never resumed in place.

## Result Processing lifecycle

```mermaid
flowchart TD
    FACTS[("Persisted Trial or Run Facts")] --> VALIDATE["Validate identity and completeness"]
    VALIDATE --> BEGIN["Start Projection Execution"]
    BEGIN --> ID["Derive facts + contract + formula identity"]
    ID --> HIT{"Identical Result Projection exists?"}
    HIT -->|yes| VERIFY["Verify contract and return existing projection"]
    HIT -->|no| COMPUTE["Bounded fact queries + metric/quality aggregation"]
    COMPUTE --> PUBLISH["Atomically publish Result Projection"]
    PUBLISH --> COMPLETE["Complete Projection Execution"]
    VERIFY --> COMPLETE
    COMPLETE --> PROJECTION[("Result Projection")]
    PROJECTION --> REPORT["Report execution"]
    PROJECTION --> EXPORT["Export execution"]
    PROJECTION --> SYNC["Remote-sync execution"]
```

Projection Execution represents an attempt; Result Projection exists only after successful atomic publication.
Same facts and contract retry idempotently, while a new contract or formula version creates a coexisting result.
Adaptive planning waits for the canonical Trial projection, never an online observation. Incomplete Runs may
produce explicitly diagnostic projections but cannot become formal performance conclusions.

Every report, export, and sync is a Post-process Execution against an identified projection. A failed delivery
can return a nonzero CLI result and be retried without changing the completed Run or projection. Result Processing
uses only self-contained Persisted Run Facts and remains functional after all sensitive preparation caches expire.

## Identity, caching, and security

Deterministic preparation artifacts require complete versioned dependency identities. A cache hit validates the
full identity; it never treats a path, modification time, similar tokenizer, or unversioned URL as proof.

- Prepared Dataset is reusable from source content, resolved route/bindings, normalization, construction-index,
  dependency, and contract identities.
- Candidate Token Index adds Prepared Dataset, tokenizer fingerprint, and token-count contract identities.
- Selection adds Prepared Dataset, Selection Policy, Selection Demand, and selection algorithm identities.
- Prepared Workload adds Selection, materialization, Protocol capability, selected tokenizer, and selected media
  content identities. It is Run-scoped if any dependency identity cannot be verified.
- Execution Plan is Run-specific and is not a reusable cache artifact.

Prepared Dataset, Prepared Workload, and Prepared Media Store are Sensitive Preparation Artifacts. They use private
access, explicit cache policy, TTL/LRU, leases, atomic publication, payload-free diagnostics, and best-effort cleanup.
Preparation failures retain a small sanitized Preparation Execution record while deleting incomplete payload stores.

This strict identity target supersedes ADR-0048 and ADR-0050 only when ADR-0052 becomes accepted and implemented.

## Recovery and status independence

| Failure | Retained | Retry |
|---|---|---|
| Workload Preparation | Sanitized Preparation Execution; valid prior caches | New Preparation Execution |
| Load Execution | Partial Run facts and interrupted status | New Run identity; may reuse preparation artifacts |
| Projection Execution | Failed attempt diagnostics; unchanged facts | New attempt converging on same projection identity |
| Post-process Execution | Completed Run and projection; failed delivery record | New post-process execution |

Run, Result Projection, and Post-process statuses are independent. Cleanup failure is recorded without replacing the
primary failure. All typed stage failures carry a persisted status identity and sanitized detail rather than a
partially valid success object.

## Non-goals

- No public `preparation`, `execution`, or `processing` TOML wrapper.
- No generic configurable pipeline or DAG engine.
- No separate Workload Indexer and Materializer Plugin seams.
- No protocol-encoded request cache in Prepared Workload.
- No payload access from Result Processing.
- No in-place continuation of interrupted Runs.
- No claim that target design documents describe current code before implementation acceptance.
