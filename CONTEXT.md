# Performance Benchmarking Context

This context describes reproducible LLM inference workloads and the facts produced while executing
them. Its language separates workload demand, physical execution, admission, and later reporting.

## Language

**Global Seed**:
The single top-level configuration value from which every stochastic Module derives an isolated random
stream. Non-random behaviour never reads it, and no nested workload, generation, admission, think-time,
or Selection configuration owns another seed.
_Avoid_: Module-local seed, shared mutable RNG, selection tie-break seed

**Logical Request**:
One workload demand derived from an independent item or one conversation turn, with one stable
identity and exactly one terminal outcome.
_Avoid_: Request attempt, HTTP request

**Attempt**:
One actual protocol execution of a Logical Request; a retry is a new Attempt for the same Logical
Request.
_Avoid_: Retry request, logical request

**Permit**:
A time-bound opportunity produced by an open-loop arrival process to admit one Logical Request.
_Avoid_: Request, token

**Rejected Request**:
A Logical Request terminated by admission before any Attempt starts.
_Avoid_: HTTP failure, unmet permit

**Deferred Request**:
A non-terminal Logical Request waiting for another admission opportunity.
_Avoid_: Rejected request, failed request

**Expired Request**:
A Deferred Request that reaches the Trial boundary without admission.
_Avoid_: Timeout attempt, rejected request

**Unmet Permit**:
A Permit that expires without admitting or rejecting a Logical Request.
_Avoid_: Rejected request, expired request

**Load Execution**:
The lifecycle stage that consumes a frozen workload plan, schedules Logical Requests, performs Attempts,
and persists raw execution facts as they occur. It succeeds only after all facts and terminal states are
durable, and excludes later metric derivation and reporting.
_Avoid_: Data preparation, post-run analysis, result reporting

**Persisted Run Facts**:
The durable identities, events, timings, outcomes, diagnostics, and terminal completeness state produced
by Load Execution. They self-contain every non-payload fact needed by Result Processing without reopening
Prepared Dataset or Prepared Workload artifacts; prompt text, response bodies, media, and credentials are
excluded by default. Partial facts remain audit evidence but cannot support formal performance conclusions.
_Avoid_: In-memory summary, derived metrics, report model

**Result Processing**:
The lifecycle stage that consumes persisted execution facts to derive metrics, quality decisions,
aggregations, reports, exports, and remote projections without initiating Attempts or rewriting raw facts.
It may run between Trials to guide an adaptive Run and again after the Run for final aggregation.
_Avoid_: Raw fact capture, Load Execution, request handling

**Result Projection**:
An immutable, version-identified derivation of metrics, quality decisions, and Trial or Sweep aggregations
from Persisted Run Facts. Repeating the same projection contract is idempotent, while a different contract
or formula version creates a coexisting projection rather than overwriting an earlier result.
_Avoid_: Raw facts, mutable metrics table, report artifact

**Projection Execution**:
One auditable attempt to produce an identified Result Projection from Persisted Run Facts under a frozen
projection contract. Failed attempts retain sanitized status and diagnostics without publishing a partial
projection; successful retries converge on the same deterministic Result Projection identity.
_Avoid_: Result Projection, Post-process Execution, mutable projection

**Online Observation**:
A transient, non-authoritative view of in-progress Load Execution used for progress display, health alerts,
and diagnostics. It cannot determine adaptive planning, formal quality, or report values, which require a
Result Projection over complete persisted facts.
_Avoid_: Result Projection, capacity evidence, final metric

**Trial**:
One independently executed and evaluated workload experiment under one frozen set of test conditions,
containing its own optional warmup followed by measured execution. Each repetition is a distinct Trial
with its own complete Allocation, execution facts, validity, and Result Projection. It completes after all
allocated candidates reach terminal states, subject only to its Maximum Trial Duration.
_Avoid_: Sweep Point, warmup phase, request batch, repetition loop

**Maximum Trial Duration**:
The explicit upper time bound for one Trial, after which remaining allocated work cannot be newly admitted.
It is not a target measurement duration: a Trial completes normally earlier when every allocated candidate
has reached a terminal state.
_Avoid_: Required duration, allocation size, inter-Trial delay

**Sweep Point**:
One unique set of explicitly swept test conditions, such as concurrency and input/output token lengths,
while the Run's workload kind, target, protocol, duration, warmup contract, and other non-swept controls stay
fixed. Its repeated Trials provide independent evidence that is aggregated only after each Trial has completed
evaluation.
_Avoid_: Trial, concurrency value alone, aggregate Trial

**Fixed Trial Sequence**:
The deterministic Point-major order of Trials declared by a fixed Sweep: Sweep Points retain their TOML list
order without value-based sorting, and each Point's Trials follow increasing repetition index.
_Avoid_: Concurrency-sorted order, repetition-major order, scheduler completion order

**Inter-Trial Delay**:
An explicit Run-level interval between one completed Trial Projection and the next Trial's warmup. It is
zero by default, is not part of either Trial's measured duration, and never acts as an implicit target reset.
_Avoid_: Trial warmup, hidden cooldown, measured idle time

**Repetition Allocation**:
The Sweep Point rule that assigns Prepared Workload candidates to repeated Trials with the same test
conditions. `reuse` assigns the same separate warmup and measured candidate sets, while the default `disjoint`
assigns non-overlapping warmup and measured sets to every repeated Trial. No mode permits any Warmup Candidate
to become a Measured Candidate within one Allocation Pool Pass; after a Pool cycle, a previously used Candidate
may receive another Trial or phase assignment.
_Avoid_: Selection copy, per-Trial self-allocation, dataset duplication

**Point Allocation**:
The rule that assigns Prepared Workload candidates among Trials belonging to different Sweep Points that
share one Selection. It is independent of Repetition Allocation because changing a test condition and
repeating one condition are different allocation relationships. Its default is `reuse`, so points compare
their conditions against the same warmup and measured candidate sets; `disjoint` is explicit when point-level
data independence is wanted. With Point `disjoint` and Repetition `reuse`, each Point owns a separate warmup and
measured reservation that all its repeated Trials reference. A changed input-token predicate creates another
Selection and Prepared Workload, while an output-token request control does not.
_Avoid_: Global repetition rule, Selection Policy, concurrency-only quota

**Allocation Block**:
A phase-separated Pool reservation from which one or more Trial Allocations take their required prefixes.
Point `reuse` combines Points in a Block sized for their largest phase demands while Point `disjoint` separates
them; Repetition `reuse` shares the applicable Block while Repetition `disjoint` creates one per repetition,
so making both axes `disjoint` gives every Trial its own Block.
_Avoid_: Per-Point reservation, shared Run allocation, Selection partition

**Allocation Pool Exhaustion Policy**:
The rule used when the remaining Prepared Workload cannot satisfy the next Trial's complete warmup and
measured Allocation. The default `cycle` begins another pass over the global Pool, including as many passes
as one complete Trial Allocation requires, while `fail` reports an exact static shortfall during preparation
or stops adaptive planning before creating an unallocatable Trial; a Trial never requests more candidates
after its Allocation is frozen. A non-empty Pool may satisfy a larger demand through `cycle`, while an empty
Pool is always terminal. A `cycle` shortfall produces one non-terminal Preparation Diagnostic containing the
Demand or adaptive Demand Envelope and actual Pool size rather than repeating a warning on every Pool Pass.
_Avoid_: Trial feed cycle, partial Trial allocation, silent early completion

**Allocation Pool Pass**:
One ordered traversal of the Prepared Workload Rank space by the global Trial allocator. `disjoint` prevents
overlap within a pass; Pool `cycle` closes the current pass and starts another from rank zero, where previously
used Candidates may receive new Trial or phase assignments, including within one Trial Allocation.
_Avoid_: Trial repetition, Feed iteration, Prepared Workload copy

**Session**:
One stateful execution of a prepared conversation within a Trial. It executes one or more Turns in
order and preserves conversation continuity between them; an independent request is not a Session.
_Avoid_: Conversation trace, Independent Request, Logical Request

**Conversation Partition Policy**:
The declared preparation rule that assigns canonical workload records to prepared conversations before
Sessions are planned. It uses an explicit conversation identity or an explicit user identity with a
declared idle-gap boundary; a missing required identity or timestamp terminates preparation rather than
being guessed, grouped into a default conversation, or treated as an intentional filter. Generated
session records already carry Generator-owned conversation membership and do not run this policy again.
_Avoid_: User fallback, implicit sessionization, conversation builder mode

**User Key**:
The canonical source-derived identity used for per-user selection, quotas, statistics, or an explicitly
selected user-idle-gap Conversation Partition Policy. Its presence does not itself create a Session.
Each Profile binding declares exactly one source field for it; another possible alias is never a runtime
fallback. If the declared field is absent, the canonical User Key is absent and any selected policy that
requires it terminates preparation. Every Turn in one Conversation Candidate must either carry the same
User Key or omit it; partial presence or multiple values terminates Workload Construction.
_Avoid_: Conversation Key, generic group key, implicit session identity, user-key fallback chain

**Post-process Execution**:
One actual report, export, or remote-sync invocation against an identified Result Projection. Its failure
and retry lifecycle is independent of the completed Run and projection and never rewrites either.
_Avoid_: Run status, Result Projection, current export state

**Eligible Unit**:
A prepared workload unit that remains available after the configured selection rules have been
applied for a Trial's data requirements.
_Avoid_: Selected request, measured request

**Warmup Unit**:
An Eligible Unit assigned to one Trial's warmup and excluded from measured execution within the same Allocation
Pool Pass. A later Pool pass may assign the same Candidate to measured execution.
_Avoid_: Measured Unit, cached first Turn

**Measured Unit**:
An Eligible Unit assigned to a Trial's measured execution and excluded from warmup within the same Allocation
Pool Pass. A later Pool pass may assign the same Candidate to warmup.
_Avoid_: Warmup Unit, successful request

## Data Resources

**Resource Locator**:
A dataset or tokenizer reference interpreted as an explicit local path, an existing relative path, or
an otherwise unresolved `namespace/name` Hub identity, in that order.
_Avoid_: File path, Hub ID, source kind

**Bundled Resource**:
An audited tokenizer or corpus asset shipped with the benchmark distribution so a supported workload can
start without contacting an external service.
_Avoid_: Download cache, user dataset

**Runtime Artifact Cache**:
A Provider-SDK-managed local cache of an external dataset or tokenizer snapshot acquired during
preparation. It is disposable preparation input identified by the resolved Provider revision; an
already Prepared Dataset does not depend on it during a Trial.
_Avoid_: Bundled resource, prepared dataset

**Resource Acquisition Policy**:
The versioned rule that resolves a dataset or tokenizer from an existing local resource first, then
HuggingFace, then ModelScope. The first provider yielding a valid artifact wins without cross-provider
content equivalence, and the policy is fixed inside Dataset Loading rather than exposed as a Slot.
_Avoid_: Hub priority configuration, automatic region detection, mirror guess

**Resource Resolution Chain**:
The internal Dataset Loading mechanism made from ordered Local, Hub, and, for tokenizers, Bundled adapters that
delegates a miss or unavailable automatic source to the next adapter. An invalid explicitly local
resource or a matched resource with failed integrity is terminal.
_Avoid_: Provider slot list, Hub plugin sequence

**Resolved Resource Revision**:
The immutable provider commit that identifies one acquired dataset or tokenizer snapshot. A locator
using the provider default may resolve to a newer revision on a later preparation.
_Avoid_: Requested revision, cached latest version

**Dataset Artifact**:
The native local file or file tree selected from a local or Hub dataset source, together with its
resource identity and selected Dataset Variant. Acquisition does not re-encode its physical format.
_Avoid_: Prepared Dataset, normalized JSONL copy, Provider cache directory

**Dataset Format**:
The physical encoding of a local Dataset Artifact, inferred by default and explicitly overridable only
for local resources. A directory is a file layout rather than a format.
_Avoid_: Dataset source, directory format, Hub Provider

**Dataset File Schema Compatibility**:
The rule for combining files in one Dataset Selection Scope by field name: missing fields become null,
and equal fields accept only lossless common-type promotion. A type conflict with no lossless common
representation terminates preparation rather than stringifying values or trusting the first file.
_Avoid_: Canonical workload schema, first-file schema, best-effort coercion

**Dataset Loading**:
The fixed Module that accepts a Resource Locator, resolves an existing local resource or downloads through
its supported Provider when needed, and physically reads the result into bounded or memory-mapped Arrow
batches with resolved provenance. It is not a Plugin Slot or public implementation choice; a recognized
resource that fails acquisition, integrity, or loading is terminal.
_Avoid_: Loader Plugin, Loader catalog, Dataset semantics, Profile-owned reader, Provider-specific row model

**Dataset Loading Concurrency**:
The bounded internal parallelism used when a Dataset Selection Scope contains multiple independently
readable files. It is automatically derived from available CPU, file count, batch size, and memory
budget and recorded in preparation diagnostics; a single ordinary JSON file remains single-stream.
_Avoid_: Dataset worker configuration, unbounded file fan-out, runtime tuning slot

**Record Normalizer**:
The sole dataset-semantics capability that maps loaded Arrow RecordBatches to zero or more records in
the single canonical Arrow workload schema declared for a Prepared Dataset. It owns semantic expansion
and emits a Normalization Rejection for every intentional filter without introducing a separate row
object model or wrapping Dataset Loading; no raw source representation crosses its output seam.
_Avoid_: Dataset adapter, row normalizer, physical reader, Hub adapter, protocol adapter

**Canonical Workload Record**:
The source-format-independent record emitted by a Record Normalizer, containing canonical model input,
identity, partition keys, historical facts, and declared request controls needed by later preparation.
Downstream stages consume it without reopening, embedding, or reinterpreting the raw source record.
_Avoid_: Raw record wrapper, protocol request, normalized source JSON

**Workload Candidate**:
The Selection-addressable description of one possible runtime workload unit derived from one or more
Canonical Workload Records. It fixes identity, record membership, and selection facts without materializing
the complete request-ready workload; an independent candidate contains one record, while a conversation
candidate may contain multiple ordered records. Reusing a candidate through `cycle` creates a new Logical
Request or Session identity while preserving the Candidate identity; it never reuses a prior Attempt or
continues a completed Session.
_Avoid_: Canonical Workload Record, Prepared Workload, Logical Request

**Workload Construction**:
The frozen preparation capability that owns the paired semantics for indexing Canonical Workload Records
as Workload Candidates and materializing selected candidates as a Prepared Workload. One adapter owns both
operations so independently configured indexing and materialization cannot disagree.
_Avoid_: Workload Builder, separate Indexer Plugin, separate Materializer Plugin

**Dataset Preparation Route**:
The frozen internal orchestration derived from Dataset configuration that orders fixed Modules and the
Profile Slot needed to produce Canonical Workload Records. A Route owns topology, and one concrete Profile
Plugin fills that semantic seam when source data requires normalization; a Route is neither a Slot, a Plugin,
nor a public configuration choice. All Routes join the same workload-construction pipeline after canonical
records exist, while diagnostics and provenance may expose the resolved Route identity.
_Avoid_: `dataset.route`, Route Plugin, pipeline Slot, configurable stage list, mandatory reader-normalizer-builder triple

**Generation Mode**:
An explicitly selected `dataset.generation.kind` that chooses a Dataset Preparation Route and owns the
requirements and meaning of its dataset path, tokenizer, canonical input kind, and generation parameters.
A mode may generate without a Dataset Source or may load and normalize source data before the shared
Random Generator; without a Generation Mode, a usable Dataset Source is required. Its canonical input
kind is explicit and independent of the later target Protocol, and each mode validates one strict typed
settings contract rather than accepting open-ended generation mappings.
The only modes are `tokenizer-random`, `text-token-random`, and `empirical-random`.
_Avoid_: Path-inferred generation, Dataset Loading fallback, implicit synthetic mode, generation kind alias

**Source-free Generation**:
The explicit input mode selected by a source-free `dataset.generation.kind`, never merely by omitting
`dataset.path`. Chassis-owned generation uses the selected mode's parameters and tokenizer facts to
produce Canonical Workload Records; Dataset Loading is absent, and no Dataset Compatibility
Profile or Record Normalizer participates. Generation is a built-in Module rather than a discoverable
Plugin, so there is no Generator Slot. An explicit empty path is invalid, and omitting both a usable
Dataset Source and a Generation mode is a configuration error.
_Avoid_: Default generation, empty dataset, empty-path sentinel, tokenizer generation Plugin, generated raw rows

**Canonical Text Source**:
The ordered text extracted only from canonical model input for Text-token Generation. It preserves
record, message, and Content Part order while excluding identities, timestamps, usage, Historical
Responses, tools, structured metadata, and media; an input with no usable text tokens is invalid.
_Avoid_: Raw scalar scan, whole-row text, protocol-serialized request, historical response corpus

**Empirical Workload Model**:
A bounded, versioned model derived only from Canonical Workload Records, any required resolved
Conversation Partition, and an identified tokenizer for empirical generation. It retains correlated
workload structure, semantic-segment lengths, token features, and tool-use patterns without merging
Historical Usage with tokenizer-derived facts or encoding a target Protocol. Input segments and token
features use the current tokenizer, while generative output-limit modeling uses Historical Completion
Tokens only.
_Avoid_: Input/output histogram, raw dataset profile, independent marginal distributions, protocol trace template

**Generation Concurrency**:
The bounded multi-process execution that materializes stable ordinal batches and merges them in ordinal
order. Each independent request or whole session derives its random stream from the global seed and unit
ordinal, while worker count is limited by CPU and Dataset memory budget and cannot change generated content.
_Avoid_: Shared random generator, worker-index seed, parallel conversation turns, unbounded generation queue

**Tool Definition**:
The lossless canonical carrier for a source tool definition, preserving order and extensible fields
without asserting a Provider's wire-level validity. Record Normalizers preserve it and Protocols validate
and encode it for a target API.
_Avoid_: OpenAI tool JSON validation, raw dataset row, request body tool

**Tool Call**:
The lossless canonical carrier for a source tool invocation or result, preserving order, call identity,
arguments, and extensible fields without binding later stages to provider wire keys. Protocols validate
whether it can be sent to a target API.
_Avoid_: `tool_calls` JSON validation, `tool_call_id` field, provider delta

**End-to-End Multimodal Dataset Support**:
The preservation of image, audio, or video content from dataset loading through normalization,
preparation, and a compatible protocol request sent to the target model.
_Avoid_: Decodable media column, load-only multimodal support

**Media Locator**:
An immutable canonical description of where source image, audio, or video content may be acquired,
including its kind, source location, and any declared media type, identity, or size. It does not prove
that the content is accessible, safe, or compatible with the selected target Protocol.
_Avoid_: Media Reference, downloaded media, provider payload

**Media Reference**:
An immutable reference from a Prepared Workload to verified local media in its Prepared Media Store,
including kind, local location, media type, content identity, and size. It never embeds binary content
or base64 and is the only media form accepted by a target Protocol.
_Avoid_: Media Locator, media payload, inline blob, temporary SDK object

**Prepared Media Store**:
The immutable local media owned by one Prepared Workload and published, leased, or evicted atomically
with it. Completed Run facts retain media identity and provenance rather than guaranteeing the bytes.
_Avoid_: Provider download cache, independent media cache, permanent result attachment

**Content Part**:
One protocol-independent, ordered component of model input: text or a Media Locator in a Canonical
Workload Record, and text or a Media Reference after Workload Materialization. Protocols alone map
prepared Content Parts to provider-specific wire encodings.
_Avoid_: OpenAI content item, inline base64, protocol payload fragment

**Media Capability**:
The declared media kinds, placements, cardinalities, and mixed-kind combinations a Record Normalizer
may produce or a target Protocol may accept. Canonical input preserves every Content Part in source
order, and Workload Materialization rejects any selected combination outside the Protocol's capability;
Protocol wire encoding may package media bytes but never transcodes their content.
_Avoid_: Runtime media guessing, best-effort media conversion

**Media Bounds**:
The hard per-item, aggregate, and decoded-structure limits applied while localizing selected media during
Workload Materialization. Effective limits are the stricter of Dataset safety and Protocol limits, while
the aggregate managed-media limit belongs to the Prepared Workload; exceeding any bound fails Workload
Preparation rather than deferring failure to Load Execution.
_Avoid_: Media warning threshold, runtime payload limit

**Tokenizer Match**:
An association between a target model identity and one exact tokenizer snapshot, including the evidence
that proves compatibility. Automatic resolution accepts only verified evidence; other matches require
an explicit tokenizer Resource Locator.
_Avoid_: Similar tokenizer, fallback tokenizer

**Tokenizer Requirement**:
The frozen preparation plan's declaration of whether exact tokenization is needed for the candidate
universe or only the selected workload. A tokenizer is absent by default and becomes mandatory only when
a selected capability cannot operate from existing facts; it is an identified resource dependency rather
than a Plugin Slot.
_Avoid_: Global tokenizer requirement, always-on token counting, Tokenizer Plugin, Provider Slot

**Dataset Compatibility Profile**:
The explicitly selected reusable compatibility definition for any source schema satisfying its contract.
It declares the Record Normalizer mapping, semantic expansion, intentional filters, and whether the resulting
workload is independent or conversational; it may accept Profile-owned typed schema mappings that preserve
those semantics and identifies an interpretation rather than a particular dataset.
_Avoid_: Automatic Profile detection, Dataset identity, Dataset name alias, raw dataset

**Historical Token Usage**:
The source-observed prompt and completion token counts from an earlier execution, retained as immutable
Prepared Dataset facts. They describe what occurred and never double as a requested output limit.
_Avoid_: Expected token count, max output tokens, tokenizer estimate

**Prepared Input Token Count**:
The token count computed for canonical model input with one identified current tokenizer during Workload
Preparation. It is derived for the complete candidate universe only when Selection depends on it and
otherwise for selected candidates only; it never becomes tokenizer-independent Prepared Dataset identity.
_Avoid_: Historical prompt tokens, provider usage, tokenizer-independent length

**Selection Input Token Count**:
The input-token value used by an input-token Selection Policy. A source record's Historical Prompt Tokens
are used when present; otherwise the current resolved tokenizer computes the value. Each value carries its
origin so mixed source-usage and tokenizer-derived values are never presented as one uniform tokenizer fact.
When a missing value cannot be computed for any record, Workload Preparation terminates rather than
excluding that record or recording a Normalization Rejection.
_Avoid_: Prepared Input Token Count, silent usage fallback, raw token field

**Candidate Token Index**:
An optional immutable mapping from every Workload Candidate identity to its Selection Input Token Count,
created only for an independent-request workload when Selection depends on exact token facts. Conversation
candidates cannot use the single-value input-token bounds because reducing multiple Turn token counts to one
value would introduce undeclared Session semantics. The index identity combines the Prepared Dataset,
token-count source policy, any tokenizer identity used for missing values, and the token-count contract
version, and it never modifies Prepared Dataset records or candidate facts.
_Avoid_: Historical usage index, Prepared Dataset column, generic enrichment framework

**Historical Response**:
The optional model output observed for a source request before preparation. It is retained independently
from model input and is never resent unless an explicit context or evaluation policy consumes it.
_Avoid_: Assistant input message, current Attempt response, opaque metadata

**Requested Output Limit**:
The maximum output tokens requested for a future Attempt, derived from an explicit source request limit
or workload override independently of Historical Token Usage. A generative Random Generator may sample
it from its declared distribution, while non-generative input kinds do not carry one. It is applied while
constructing the future request and never acts as a Candidate Selection predicate. An explicit Trial
override replaces the Prepared Request Template's value for every independent request or Conversation Turn;
without an override, each template value is retained, and a Retry keeps the same effective limit.
_Avoid_: Historical completion tokens, expected output tokens

**Replay Output Policy**:
The explicit rule that may derive a future Attempt's Requested Output Limit from source request controls,
Historical Token Usage, or a workload override. A Profile never activates this policy implicitly.
_Avoid_: Completion-token fallback, normalizer output limit, hidden max tokens

**Normalization Rejection**:
The persisted fact that one identified source record was intentionally excluded by a Dataset
Compatibility Profile for a stable reason. It contains source and Profile identity but no source payload;
an unexpected parsing, schema, or execution failure is not a Normalization Rejection.
_Avoid_: Normalization error, skipped bad row, sampled issue

**Dataset Variant**:
The selected subset and split within a Hub dataset. A unique value may be inferred, while multiple
available values require an explicit selection.
_Avoid_: Dataset format, Dataset Compatibility Profile

**Dataset Selection Scope**:
The declared completeness boundary of a dataset input: one explicit file, the files present in an
unmanaged local directory, or the complete Provider-declared files of a Hub variant or managed snapshot.
An unmanaged directory recursively selects its single detected Dataset Format; multiple detected
formats require an explicit format that selects only matching files rather than merging formats.
_Avoid_: Sampling selection, inferred missing shards

**Dataset Source Order**:
The deterministic order key of selected dataset records, using relative path and in-file row position
by default. A Dataset Compatibility Profile may replace the file portion with a parsed filename
timestamp and relative-path tie-breaker; loading may materialize records in parallel completion order,
while the default Orderer derives rank from the stable key and an explicitly selected Orderer may
replace it with another declared ordering.
_Avoid_: Filesystem enumeration order, worker completion order, guessed timestamp order

**Selection Order**:
The deterministic rank defined by a Selection Policy for eligible Prepared Dataset candidates. Its
default uses chronological order when every candidate has a Historical Start, otherwise Dataset Source
Order when none has one. A population mixing present and absent Historical Starts is invalid rather than
being partially reordered. The logical meaning is independent of whether execution uses streaming, top-K,
external sort, or a fused query.
_Avoid_: Ingestion order, worker completion order, physical sort artifact

**Selection Policy**:
The complete declared rule for candidate eligibility and order, including predicates, ordering, quotas,
deterministic seeds, and any explicit candidate-pool cap. It does not repeat the number of candidates
required by Trials; one Selection module may fuse or push down its clauses without changing their semantics.
It may reference only closed canonical candidate facts and never raw source fields, source-schema paths, or
arbitrary metadata dimensions. It is one public policy, not separately configured Orderer and Selector
Plugins; internal predicate, ranking, and quota steps remain implementation details. It has one fixed typed
structure with optional input-token bounds and an optional User Key quota; it is not an ordered list of
selectors or an arbitrary composition DSL. When both constraints are present, input-token bounds determine
eligibility first, the default Selection Order establishes priority, the User Key quota retains each user's
highest-priority candidates, and Selection Demand then limits the total. A shortfall is terminal under Pool
`fail`; under Pool `cycle`, every surviving Candidate forms the finite Pool and only zero survivors is terminal.
When neither constraint is present, the policy is `all`; a User Key quota never round-robins users or
introduces randomness. Input-token bounds are an explicit inclusive minimum and maximum; equal endpoints
mean an exact match, and Selection never invents a tolerance or bucket. They apply only to independent-request
candidates; a conversation workload requires a separate explicitly defined Session policy rather than an
implicit Turn aggregation.
_Avoid_: Orderer Plugin, Selector Plugin, filter-only pipeline, raw-field selector, selector-orderer chain

**Selection Demand**:
The exact or bounded number of candidates required for one Run, derived from Trial descriptions, warmup,
measured counts, concurrency multipliers, Point Allocation, and Repetition Allocation. It is computed rather
than configured as a duplicate Selection Policy limit. Selection never returns more than this Demand; Pool
`cycle` may accept fewer surviving Candidates but never expands materialization beyond it. Every count is in
whole Workload Candidates: one independent request or one complete conversation Session, never individual
Turns from a Session.
_Avoid_: Selector limit, candidate-pool cap, measured count alone

**Adaptive Search Demand Envelope**:
The preparation-time upper bound on unique candidates an adaptive SLO search may consume from one immutable
Prepared Workload. Point reuse requires the largest possible Point demand; Point disjointness requires the
largest valid path for the selected Adaptive Search Method. A binary path contains its seed prefix and one
bracket's worst midpoint refinement, while an interpolated path contains its seed prefix and one bracket's
largest result-driven refinement sequence only until the remaining bracket reaches the configured concurrency
tolerance. It never assumes tolerance one or reserves the whole integer domain. Every search-generated Point
contributes the Run's full configured repetitions rather than one special search Trial.
_Avoid_: Whole-domain reservation, largest-two estimate, runtime artifact growth

**Adaptive Search Method**:
The rule that chooses the next numeric concurrency Point inside an established passing/failing bracket. The
default `interpolated` method estimates the boundary from projected SLO metrics and falls back to a midpoint,
while explicit `binary` always refines by midpoint; both stop at the declared concurrency tolerance.
_Avoid_: Allocation Policy, default binary search, unbounded optimizer

**SLO Seed Prefix**:
The consecutive leading subset of explicitly configured adaptive concurrency Points actually evaluated in
their declared order until the search forms its first passing/failing bracket or terminates without one.
_Avoid_: Entire integer domain, largest two concurrencies, all configured seeds unconditionally

**Adaptive Sweep Point**:
A Sweep Point generated by the SLO search after evaluating earlier Result Projections. It inherits the Run's
complete Trial contract and repetition count, and the search advances only after all of its Trial Projections
have been aggregated.
_Avoid_: Search probe request, single-Trial Point, provisional concurrency

**Sweep Termination**:
The ordered rule that ends a fixed or adaptive Sweep. Without SLO or an optional stop criterion, every declared
Point runs; adaptive search stops after a tolerance-bounded bracket refinement or after exhausting seeds without
a bracket, while a stop criterion may end seed expansion only before a bracket exists. Hard failures always take
precedence, and a formed bracket always takes precedence over the optional stop criterion.
_Avoid_: Scheduler cancellation, quality qualification, arbitrary early exit

**Sweep Stop Criterion**:
An optional metric threshold that ends adaptive seed expansion before a pass/fail bracket exists, or ends a
fixed Sweep at the first triggering Point. It is a termination control rather than a replacement for SLO
capacity qualification; once adaptive search has a bracket, the search completes before this criterion is used.
_Avoid_: Capacity Criterion, Sweep Guard, client-health hard failure

**Metric Catalog**:
The authoritative registry of reportable metric names, allowed statistics, units, workload applicability, and
availability rules used by Result Projection, SLO criteria, and Sweep Stop Criteria. Configuration validation
consults it before preparation and lists the valid metric/statistic pairs when a reference is unknown. The
canonical latency and throughput metrics are `ttft`, `tpot`, `itl`, `e2el`, and `decode_throughput`. `ttft`,
`itl`, and `e2el` allow `mean`, `median`, `min`, `max`, `p90`, `p95`, and `p99`. `decode_throughput` allows
`am` (arithmetic mean), `hm` (harmonic mean), `twm` (token-weighted mean), `tm` (two-sided 10% truncated mean),
`median`, `min`, `max`, `p90`, `p95`, and `p99`. `tpot` allows `am`, `twm`, `tm`, `median`, `min`, `max`, `p90`,
`p95`, and `p99`, but not `hm`. `mean` and `am` are metric-specific canonical names, not aliases; a metric may
use only the statistics declared by its Catalog entry.
_Avoid_: Metric string table, report-only enum, ad hoc criterion parser

**Metric Criterion**:
A typed comparison of one Metric Catalog name and one allowed statistic against a normalized threshold. A
criterion set is an implicit AND and may reference each canonical metric at most once; SLO and stop sets are
independent. Enum-like names are case-insensitive after whitespace trimming, while payload-like strings retain
their declared case.
_Avoid_: Metric expression string, duplicate-statistic condition, free-form formula

**Trial Candidate Demand**:
The explicit typed amount of measured Workload Candidates requested by a Trial plan: either one fixed
positive count or a positive multiplier of that Trial's concurrency. It belongs to Trial planning and is
expanded into Selection Demand only after Point and Repetition Allocation are known; per-Point count lists,
implicit interpolation, and an `all` demand are not supported.
_Avoid_: Selection filter, selector cap, Turn count

**Selection**:
The immutable ordered set of candidate identities produced by applying one Selection Policy and Selection
Demand to one Prepared Dataset, together with identity and provenance sufficient to reproduce and audit
the choice. It references candidates without duplicating their complete request payloads.
_Avoid_: Selection Policy, Prepared Workload, selected dataset copy

**Prepared Dataset**:
The immutable, Selection-independent candidate universe produced after source loading and normalization
or a Generation Mode. It authoritatively validates and indexes the complete Dataset Selection Scope,
including records no later Selection chooses, and self-contains complete canonical records, Workload
Candidates, membership, and facts sufficient for repeatable Selection and later materialization without
the source Profile, Dataset Loading Module, or raw source representation.
_Avoid_: Partially validated selection, selected workload, Prepared SQLite DB, Provider cache

**Prepared Workload**:
The immutable, Selection-specific workload materialized from one Prepared Dataset after candidate order
and filtering are frozen. It self-contains only selected, allocation-independent request templates and
localized media that have passed the selected target Protocol's capability checks, and may be shared
read-only by multiple Trials; a Protocol later combines each template with Trial request controls and
runtime Session context to produce the final wire body.
_Avoid_: Prepared Dataset, Selection, HTTP request batch

**Prepared Workload Rank**:
The zero-based dense position of one final selected Candidate within one Prepared Workload, assigned after
filtering, priority, quota, and Selection Demand are complete. It is an internal Allocation address rather
than Candidate identity, source order, raw row position, or Parquet physical order.
_Avoid_: Dataset Source Order, Candidate ID, display order, physical row number

**Trial Allocation**:
The complete immutable assignment of Prepared Workload Ranks to one Trial's warmup and measured phases,
frozen before the Trial starts. One continuous Pool cursor assigns warmup first and measured second without a
phase reset; a Pool cycle may represent either phase as multiple ordered rank ranges across one or more Pool
Passes, so a Rank may be assigned more than once within one Trial. Each assignment creates a new Logical Request
or Session, and the Trial never extends its Allocation during execution.
_Avoid_: Selection, candidate copy, runtime cursor growth

**Run Provenance**:
The traceable fact set that identifies how one Run was prepared and executed, including its effective
execution configuration, Prepared Dataset and selection identity, frozen module and adapter bindings,
scheduling and formula contracts, and relevant runtime facts. Its canonical identity determines whether
an interrupted Run is retained for audit, but a new Run is required for every re-test.
_Avoid_: Run metadata, result schema, display summary

**Sweep Point Evidence**:
The versioned fact set produced by aggregating the Trials at one Sweep Point, including statistics,
qualification, availability, and valid, expected, and missing sample counts. It does not replace the
underlying Trial facts.
_Avoid_: Trial summary, display summary, metric formula

**Workload Preparation**:
The pre-execution lifecycle stage that turns declared data and workload intent into a frozen,
protocol-independent Execution Plan. It includes Trial Preparation and ends before wire encoding or any Attempt.
_Avoid_: Generic data processing, Load Execution, HTTP request construction

**Target Preflight**:
A bounded Workload Preparation exchange with the target used only to resolve authoritative model identity,
health, capabilities, or diagnostics required by an Execution Plan. It creates no Logical Request or Attempt
and its traffic, latency, and outcome are excluded from benchmark performance results.
_Avoid_: Warmup, benchmark request, Load Execution

**Preparation Execution**:
One auditable invocation of Workload Preparation, identified before processing starts and completed or
failed independently of any Run. It retains sanitized stage, identity, count, and resource diagnostics
and links successful immutable preparation artifacts while incomplete payload artifacts are discarded.
_Avoid_: Run, Prepared Dataset, terminal error log

**Sensitive Preparation Artifact**:
Any local preparation artifact containing canonical payload, user-associated data, or media, including a
Prepared Dataset, Prepared Workload, or Prepared Media Store. It is governed by private access, explicit
cache retention, leases, and payload-free diagnostics rather than ordinary report retention.
_Avoid_: Result Projection, harmless cache file, anonymized hash

**Execution Plan**:
The immutable output of Workload Preparation that identifies a Prepared Workload, frozen bindings, and
either fixed Trial allocations or a bounded adaptive planning contract needed by Load Execution. An
adaptive plan may derive its next Trial only from a versioned Result Projection.
_Avoid_: HTTP request batch, mutable runtime state, configuration file

**Trial Preparation**:
The part of Workload Preparation that derives Trial descriptions, warmup rules, and Selection Demand
before Selection, materializes the resulting Prepared Workload, and then freezes Trial Allocation against
its ranks without changing its request templates.
_Avoid_: Trial execution, runtime scheduling, measured phase

**Feed Plan**:
The immutable part of an Execution Plan that identifies one Trial's ordered Prepared Workload rank ranges,
prefetch bounds, completion boundary, and request-control overlays without holding live I/O resources.
_Avoid_: Workload Feed, SQLite cursor, runtime queue, single-window assumption

**Workload Feed**:
The Load Execution adapter that opens a bounded, read-only stream over one Feed Plan and its self-contained
Prepared Workload, which is its only data artifact input. Its cursor, queue, worker, backpressure, and
starvation diagnostics are Trial-scoped runtime state.
_Avoid_: Feed Plan, dataset preparation, Selection query

**Input Starvation**:
The terminal client-side invalidation of a Trial when its bounded streaming data pipeline cannot supply
a selected input by the time workload demand requires it. Its partial facts remain diagnostic evidence
but are excluded from performance and capacity conclusions.
_Avoid_: Target underperformance, source exhaustion, hidden feed wait

**Data Supply Envelope**:
The qualified row-rate and payload-byte-rate that the bounded data pipeline can sustain for a declared
input profile without Input Starvation or memory-limit violation. Each Run calibrates its exact selected
data path and must retain supply headroom over expected or warmup-observed consumption before measurement.
_Avoid_: Target throughput, one-time scan speed, unbounded producer benchmark

## Configuration and Dataset Generation

**Benchmark Case**:
A complete declared configuration for preparing and executing benchmark Trials, including target,
dataset, workload, selection, quality, and result destinations. It describes intended execution and is
not itself a Run or a result report.
_Avoid_: Run, result database, command plan

**Dataset Statistics**:
Descriptive facts about a prepared dataset, such as unit counts, token-length distributions, turns, and
rejections, produced without invoking the target service.
_Avoid_: Benchmark result, qualification evidence

**Declared Generation Distribution**:
A strictly typed distribution explicitly configured to generate workload facts without learning its
parameters from another dataset, including constant, uniform, normal, Poisson, Zipf, weighted, and mixture.
_Avoid_: Open generation mapping, empirical fallback, observed profile

**Source Token Stream**:
The deterministic sequence formed by applying the resolved tokenizer to a Canonical Text Source in its
preserved order. Generation consumes stable ordinal-mapped token windows and deterministically cycles the
stream when exhausted; a source with no usable text tokens is invalid.
_Avoid_: Raw scalar scan, random token pool, protocol serialization, preserved dataset records

**Text-token Generation**:
Generation of workload text from stable configured-length windows of a Source Token Stream, without
learning the source dataset's length, structure, or conversation distributions.
_Avoid_: Raw corpus reader, Dataset replay, Empirical-random Generation

**Empirical-random Generation**:
Generation of new canonical workload data by sampling a bounded Empirical Workload Model derived from
normalized source data, including correlated structure, semantic lengths, token features, and tool use.
_Avoid_: Empirical Generation Plugin, raw dataset sampling, independent length histograms
# Benchmark qualification additions

- Fixed workloads validate initial dataset/session cardinality before network I/O.
- Runtime tail underfill remains in overall facts and is excluded from occupancy steady windows.
- Capacity and sweep points require both an available steady window and healthy client diagnostics.
- Remote tokenizer/dataset resources are prepare-time, revision-pinned runtime-cache entries, never release assets.
- LongAlpaca, legacy/swift ShareGPT and OpenAI Responses are canonical plugins; SWE-Smith is excluded.
