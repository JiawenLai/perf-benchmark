# Performance Benchmarking Context

This context describes reproducible LLM inference workloads and the facts produced while executing
them. Its language separates workload demand, physical execution, admission, and later reporting.

## Language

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

**Session**:
One stateful execution of a prepared conversation within a Trial. It executes one or more Turns in
order and preserves conversation continuity between them; an independent request is not a Session.
_Avoid_: Conversation trace, Independent Request, Logical Request

**Post-process Execution**:
One actual export or remote-sync invocation against persisted benchmark facts.
_Avoid_: Run output, current export state

**Eligible Unit**:
A prepared workload unit that remains available after the configured selection rules have been
applied for a Trial's data requirements.
_Avoid_: Selected request, measured request

**Warmup Unit**:
An Eligible Unit assigned exclusively to one Trial's warmup. A Warmup Unit may produce traceable
warmup facts, but it is never assigned to measured execution anywhere in the same Run.
_Avoid_: Measured Unit, cached first Turn

**Measured Unit**:
An Eligible Unit assigned to a Trial's measured execution. It is never a Warmup Unit in the same
Run, even when measured data is reused across Trials.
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
content equivalence, and the policy is fixed by the tool rather than configured per Run.
_Avoid_: Hub priority configuration, automatic region detection, mirror guess

**Resource Resolution Chain**:
One bound resolver made from ordered Local, Hub, and, for tokenizers, Bundled adapters that delegate a
miss or unavailable automatic source to the next adapter. An invalid explicitly local resource or a
matched resource with failed integrity is terminal.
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

**Dataset Loading Chain**:
One bound loading capability that tries installed official HuggingFace and ModelScope SDKs before a
PyArrow scanner, accepting only batch-bounded or memory-mapped Arrow output from every path. Only an
unavailable or inapplicable loader delegates; a recognized resource that fails loading is terminal.
_Avoid_: Reader selection configuration, Provider-specific row model

**Dataset Loading Concurrency**:
The bounded internal parallelism used when a Dataset Selection Scope contains multiple independently
readable files. It is automatically derived from available CPU, file count, batch size, and memory
budget and recorded in preparation diagnostics; a single ordinary JSON file remains single-stream.
_Avoid_: Dataset worker configuration, unbounded file fan-out, runtime tuning slot

**Record Normalizer**:
The batch-in, batch-out dataset compatibility capability that maps loaded Arrow RecordBatches to the
single canonical Arrow workload schema declared for a Prepared Dataset, without introducing a separate
row object model.
_Avoid_: Dataset adapter, row normalizer, physical reader, Hub adapter, protocol adapter

**End-to-End Multimodal Dataset Support**:
The preservation of image, audio, or video content from dataset loading through normalization,
preparation, and a compatible protocol request sent to the target model.
_Avoid_: Decodable media column, load-only multimodal support

**Media Reference**:
An immutable description of image, audio, or video content in a managed local resource, including its
kind, location, media type, content identity, and size. Remote media is localized during preparation;
Prepared facts retain the reference, not binary content or base64.
_Avoid_: Media payload, inline blob, temporary SDK object

**Prepared Media Store**:
The immutable local media owned by one Prepared Dataset and published, leased, or evicted atomically
with it. Completed Run facts retain media identity and provenance rather than guaranteeing the bytes.
_Avoid_: Provider download cache, independent media cache, permanent result attachment

**Content Part**:
One protocol-independent, ordered component of model input: either text or a Media Reference. Record
Normalizers produce Content Parts, while Protocols alone map them to provider-specific wire encodings.
_Avoid_: OpenAI content item, inline base64, protocol payload fragment

**Media Capability**:
The declared media kinds, placements, cardinalities, and mixed-kind combinations a Record Normalizer
may produce or a target Protocol may accept. Canonical input preserves every Content Part in source
order, and preparation rejects any combination outside the Protocol's capability; Protocol wire
encoding may package media bytes but never transcodes their content.
_Avoid_: Runtime media guessing, best-effort media conversion

**Media Bounds**:
The hard per-item, aggregate, and decoded-structure limits applied while localizing dataset media during
preparation. Effective per-item and decoded-structure limits are the stricter of Dataset safety and
Protocol limits, while the aggregate managed-media limit belongs to the Dataset; exceeding any bound
rejects preparation rather than deferring failure to a Trial.
_Avoid_: Media warning threshold, runtime payload limit

**Tokenizer Match**:
An association between a target model identity and one exact tokenizer snapshot, including the evidence
that proves compatibility. Automatic resolution accepts only verified evidence; other matches require
an explicit tokenizer Resource Locator.
_Avoid_: Similar tokenizer, fallback tokenizer

**Tokenizer Requirement**:
The frozen preparation plan's declaration of whether exact tokenization is needed. A tokenizer is absent
by default and becomes mandatory only when a selected capability cannot operate from existing facts.
_Avoid_: Global tokenizer requirement, always-on token counting

**Dataset Compatibility Profile**:
The declared mapping and intentional row filters from one public dataset schema to the canonical
workload unit and its execution semantics, including whether it is independent or conversational.
_Avoid_: Dataset name alias, raw dataset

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
The deterministic rank logically assigned by an Orderer to all Prepared Dataset units before the
Selector chain runs. Selectors preserve surviving ranks, while an equivalent physical query plan may
fuse ordering and selection without materializing the logical intermediate.
_Avoid_: Final ordering pass, ingestion order, selector input accident

**Orderer**:
The sole dataset-selection capability that derives deterministic rank from declared keys before any
Selector runs. Historical, random, composite, and Dataset Source Order ranking belong here rather than
in a Loader or Selector.
_Avoid_: Loader sort, selector ranking, final sorter

**Selector**:
A capability that filters, applies quotas to, or truncates Selection Order while preserving the rank of
surviving units. Random or historical choice is expressed by composing the corresponding Orderer with
ordinary selection rather than embedding another ordering inside a Selector.
_Avoid_: Sampler with hidden ordering, random selector, historical-earliest selector

**Local Dataset Content Identity**:
The content-derived identity of the selected data files and control metadata that determine one local
Dataset Selection Scope, computed by deterministic relative-path aggregation of per-file hashes even
when files are hashed in bounded parallel. A selected-file membership or content change invalidates any
Prepared Dataset derived from the previous identity and terminates a preparation that observes the
change; unrelated files and modification time do not participate in identity.
_Avoid_: Path identity, modification-time identity

**Prepared Dataset**:
The immutable logical workload produced after loading, normalization, and workload construction, with
one canonical input schema plus identity and diagnostics sufficient for reuse and Selection. Its bounded
physical storage is an internal implementation detail rather than part of the domain contract.
_Avoid_: Prepared SQLite DB, Provider cache, in-memory record list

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

**Trial Preparation**:
The pre-runtime process that turns workload demand, warmup rules, and Selection requirements into
frozen Trial descriptions, Selection facts, and Trial Allocation facts before any Attempt or target I/O.
_Avoid_: Trial execution, runtime scheduling, measured phase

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

**Explicit Synthetic Distribution**:
A declared distribution used to generate workload data without learning its parameters from another
dataset, including constant, uniform, normal, Poisson, Zipf, and custom weighted distributions.
_Avoid_: Empirical distribution, observed profile

**Source Token Stream**:
The deterministic sequence formed by tokenizing scalar values projected from loaded dataset columns in
source order and discarding row boundaries. Field names, serialization syntax, nulls, binary values,
and multimedia content are excluded; generation consumes contiguous token windows and deterministically
cycles the stream when exhausted. A source with no usable text tokens is invalid.
_Avoid_: Random token pool, preserved dataset records

**Token Corpus Generation**:
Generation of workload text by taking consecutive configured-length windows from a Source Token Stream,
without learning the source dataset's length or conversation distributions.
_Avoid_: Dataset replay, Empirical Dataset Generation

**Empirical Dataset Generation**:
Generation of new workload data from distributions observed in a source dataset, including any
conversation shape and turn-growth relationships derived from that source.
_Avoid_: Fixed-length synthetic generation, dataset statistics

**Empirical Generation Plugin**:
An independently bound dataset-generation capability that derives and applies empirical distributions
from a source dataset; it is separate from explicit synthetic distributions and is not a CLI profile
creation step.
_Avoid_: Profile-generation command, synthetic-token mode
# Benchmark qualification additions

- Fixed workloads validate initial dataset/session cardinality before network I/O.
- Runtime tail underfill remains in overall facts and is excluded from occupancy steady windows.
- Capacity and sweep points require both an available steady window and healthy client diagnostics.
- Remote tokenizer/dataset resources are prepare-time, revision-pinned runtime-cache entries, never release assets.
- LongAlpaca, legacy/swift ShareGPT and OpenAI Responses are canonical plugins; SWE-Smith is excluded.
