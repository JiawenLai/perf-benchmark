# Dataset Preparation Routes, External Loaders and Profiles, and Canonical Generation

Status: ready-for-agent
Triage: ready-for-agent

## Problem Statement

As a benchmark operator and dataset extension author, I need dataset preparation to have clear ownership
from physical loading through canonical workload construction, so that I can use existing datasets, add
repository-external compatibility support, or generate workloads without understanding or extending an
accidental Reader/Normalizer/Builder pipeline.

The current implementation requires exactly one Reader, one Normalizer, and one WorkloadBuilder for every
dataset. Random generation therefore impersonates physical reading through generated source descriptors,
Profiles can wrap or replace Readers, and runtime deserialization can preserve a raw source wrapper and run
dataset normalization again. The Plugin interface is built-in-only and partially untyped, while Profiles,
physical formats, generation, workload construction, cache identity, and Protocol request encoding leak
knowledge into one another.

This shape makes common behavior hard to explain and extend. A Profile cannot be installed independently
without central registration. Automatic recognition is not a first-class resolution step. A dataset with
the same compatible schema as another dataset is encouraged to acquire a new name-specific adapter rather
than reuse one compatibility contract. OpenAI Messages fields are conflated through fallback chains, and
historical token usage can be confused with future request limits. Text-token and empirical generation read
raw values directly, empirical generation models little beyond length, and random generation repeats
expensive tokenizer work in one process.

The result must preserve the source's meaningful content, order, and organization through normalization,
but it must not validate Provider wire correctness while preparing the dataset. Once normalization finishes,
no raw representation or source-field knowledge may be visible downstream. Protocol compatibility belongs
to request-body encoding after dataset preparation, ordering, and selection.

## Solution

Replace the mandatory Reader/Normalizer/Builder graph with one chassis-owned `DatasetPreparer` whose
interface is the primary preparation and test seam. Configuration first becomes a short-lived Dataset
Preparation Intent. Automatic Loader and Profile requests resolve in dependency order, after which an
immutable Resolved Dataset Preparation Route contains only concrete Slot Bindings and fixed Module settings.
Stateful Plugin instances exist only during Route execution.

Support four private, flat Routes: source dataset, tokenizer-random, text-token-random, and empirical-random.
Routes are a closed tagged union derived from ordinary configuration; they are not public configuration,
Plugins, nested pipelines, or a generic DAG. Loader and Dataset Compatibility Profile are the only dataset
preparation Plugin Slots. Workload construction, Conversation Partition Policy, Random Generator, Empirical
Model Builder, Canonical Record Sink, Preparation Journal, and tokenizer runtime remain chassis-owned fixed
Modules or resolved resources.

Source-backed Routes resolve a Loader, physically read bounded Arrow batches, resolve a Profile, and invoke
the Profile-owned Record Normalizer exactly once. The Loader owns local-first resource acquisition and
physical decoding but no dataset semantics. The Profile owns its compatibility probe, typed settings,
capabilities, semantic expansion, intentional filters, and Record Normalizer factory but cannot perform I/O
or replace the Loader. Automatic Loader and Profile detection are host-owned resolvers that fill Slots; they
are not Plugins inserted into those Slots.

All Routes converge on a bounded Canonical Record Sink and separate Preparation Journal. The sink accepts
only Canonical Workload Records and hands them to fixed Workload Construction. The journal stores
Normalization Rejections, detection evidence, generation statistics, diagnostics, and provenance as
independent facts. `PreparedDatasetRef` locates the published result without becoming a central manifest.
Prepared Dataset caching remains a private best-effort optimization based only on normalized startup
configuration, Dataset Resource Locator, and global seed.

Random generation emits Canonical Workload Records directly. Tokenizer-random needs no Dataset Source,
Loader, Profile, or Normalizer. Text-token-random and empirical-random first load and normalize their source,
then use canonical data only. Every mode declares its canonical input kind and uses a resolved tokenizer
resource. Generation runs stable ordinal batches in a bounded process pool, derives each independent unit or
whole session random stream from global seed plus unit ordinal, initializes one tokenizer per worker, and
merges results by ordinal so worker count affects speed but not content or order.

Prepared Dataset remains Protocol-independent. Run assembly rejects static input-kind incompatibility before
a Trial, while a Protocol encoder rejects record-specific content it cannot encode immediately before
transmission. Dataset preparation never revisits raw data or retries another Profile to accommodate a
Protocol.

## User Stories

1. As a benchmark operator, I want ordinary source preparation to be selected by providing a Dataset Source
   without a Generation Mode, so that existing datasets remain the default workload source.
2. As a benchmark operator, I want `dataset.path` to identify a real source rather than a mode switch, so
   that an empty path cannot silently request random generation.
3. As a benchmark operator, I want omitting both a usable Dataset Source and a Generation Mode to fail during
   configuration, so that a Run cannot proceed without prepared data.
4. As a benchmark operator, I want an omitted Loader binding to request automatic resolution, so that common
   local and Hub formats require no Loader name.
5. As a benchmark operator, I want to bind a concrete Loader directly, so that ambiguous or specialized
   physical sources remain usable without automatic detection.
6. As a dataset extension author, I want to publish a Loader through a Python entry point, so that new
   physical formats can be installed without modifying the benchmark repository.
7. As a dataset extension author, I want the Loader interface to accept a Resource Locator and emit bounded
   or memory-mapped Arrow batches, so that physical acquisition and reading have one clear contract.
8. As a dataset extension author, I want Loader settings to use a strict Plugin-owned model, so that invalid
   configuration fails before acquisition begins.
9. As a benchmark operator, I want automatic Loader resolution to try Local, HuggingFace, then ModelScope in
   a fixed order, so that resource acquisition is predictable.
10. As a benchmark operator, I want an invalid explicit or existing local source to fail terminally, so that
    an accidental path is not reinterpreted as a Hub identity.
11. As a benchmark operator, I want only Provider not-found or unavailable outcomes to advance to the next
    automatic source stage, so that integrity and read failures are not hidden by fallback.
12. As a benchmark operator, I want multiple applicable Loaders within one source stage to produce an
    ambiguity error, so that Plugin installation order cannot silently select physical behavior.
13. As a dataset extension author, I want Loader detection facts to describe physical applicability only,
    so that a Loader cannot claim dataset semantics or emit workload units.
14. As a benchmark operator, I want an omitted Dataset Compatibility Profile to request automatic detection,
    so that common compatible schemas need no Profile name.
15. As a benchmark operator, I want to bind a concrete Profile directly, so that intentionally ambiguous
    schemas can be interpreted explicitly.
16. As a dataset extension author, I want to publish a Profile through a Python entry point, so that source
    compatibility can be installed without a host release.
17. As a dataset extension author, I want one code-defined Profile Definition to own identity, version,
    strict settings, capabilities, probe, and Record Normalizer factory, so that executable metadata has one
    source of truth.
18. As a dataset extension author, I want no required YAML registration manifest, so that Profile metadata
    cannot drift from its implementation.
19. As a dataset extension author, I want a Profile to describe a reusable compatibility contract rather
    than one named dataset, so that another dataset with the same schema can reuse it.
20. As a dataset extension author, I want a small typed schema-variant settings model for harmless field or
    nesting differences, so that compatible datasets do not require one Plugin per alias.
21. As a benchmark maintainer, I want semantic expansion, filtering, or workload meaning changes to require
    another Profile, so that a generic mapping DSL does not absorb dataset semantics.
22. As a benchmark operator, I want automatic Profile detection to bind only when exactly one installed
    Profile returns `MATCH`, so that ambiguity never becomes an implicit priority decision.
23. As a benchmark operator, I want zero or multiple Profile matches to report candidate evidence and
    require an explicit Profile, so that I can resolve ambiguity deliberately.
24. As a benchmark operator, I want `INCONCLUSIVE` to remain distinct from `MATCH` and `NO_MATCH`, so that
    bounded evidence is not mistaken for authoritative normalization.
25. As a benchmark operator, I want no confidence score, ranking, or best-match fallback, so that installing
    a new Profile cannot silently change interpretation by score.
26. As a dataset extension author, I want each Profile to publish its own compatibility probe, so that an
    external Profile becomes automatically detectable when installed.
27. As a benchmark maintainer, I want the host resolver to contain no dataset-name or field-shape registry,
    so that compatibility knowledge remains local to each Profile.
28. As a benchmark operator, I want every Profile probe to receive the same immutable bounded Dataset Probe,
    so that candidate conclusions are comparable.
29. As a benchmark operator, I want Profile Detection bounded by deterministic file, row, byte, and execution
    limits across the Dataset Selection Scope, so that automatic recognition remains safe for large data.
30. As a security reviewer, I want Profile probes to be pure and unable to reopen files, use the network,
    tokenize data, inspect Protocol configuration, or persist side effects, so that external Plugins cannot
    reverse the Loader-to-Profile dependency.
31. As a benchmark operator, I want full normalization to remain authoritative after a bounded match, so that
    an incompatible later record terminates preparation rather than triggering redetection or fallback.
32. As a benchmark operator, I want explicit Profile settings validated only after the named external
    Definition is discovered, so that Plugin-owned settings remain strictly typed without central literals.
33. As a benchmark operator, I want unknown Profile kinds, settings without an explicit Profile, unknown
    fields, and invalid values to fail before preparation, so that automatic and explicit intent cannot mix.
34. As a benchmark maintainer, I want a Record Normalizer to convert loaded Arrow batches into Canonical
    Workload Records exactly once, so that downstream stages never import or rerun Profile code.
35. As a benchmark maintainer, I want no raw row, source-schema path, wrapper, or embedded source JSON after
    normalization, so that ordering, selection, allocation, and execution consume one stable abstraction.
36. As a dataset extension author, I want the Record Normalizer to preserve source content, order, and
    organization in canonical structures without asserting Provider wire correctness, so that compatible
    Protocols can interpret it later.
37. As an audit consumer, I want every intentional Profile filter persisted as a Normalization Rejection with
    source identity, Profile identity, and stable reason code but no source payload, so that population loss
    is explainable without leaking data.
38. As a benchmark operator, I want unexpected parsing, schema, and execution failures to terminate
    preparation rather than become rejections, so that broken data is not silently skipped.
39. As a data auditor, I want source request identities to remain unique within the Dataset Selection Scope,
    so that records cannot silently overwrite or merge.
40. As an OpenAI Messages user, I want top-level `id` mapped only to canonical source request identity, so that
    physical `source_ref` is never used as a semantic fallback.
41. As an OpenAI Messages user, I want top-level `messages` mapped only to canonical model input, so that
    `request_body.messages` cannot silently substitute.
42. As an OpenAI Messages user, I want top-level `usage.prompt_tokens` and `usage.completion_tokens` mapped
    only to Historical Token Usage, so that response-body aliases cannot change observed facts.
43. As an OpenAI Messages user, I want top-level `token_name` mapped only to User Key, so that `user_id` or a
    row-level `or` chain cannot change selection and partition semantics.
44. As an OpenAI Messages user, I want top-level `created` mapped only to source timestamp, so that
    `created_at` cannot silently substitute.
45. As an OpenAI Messages user, I want all six confirmed source paths required and strictly typed on every
    record, so that one Profile does not become an undocumented union of unrelated schemas.
46. As an OpenAI Messages user, I want optional top-level `tools` preserved as request input and absent tools
    treated as absent, so that no alternate source is guessed.
47. As an OpenAI Messages user, I want optional `response_body_content` preserved as Historical Response, so
    that prior output remains available to explicit evaluation or replay policy without being resent.
48. As a Protocol author, I want Tool Definitions, Tool Calls, and Tool Results preserved in an extensible
    protocol-independent carrier, so that wire-specific validation stays in the Protocol.
49. As a benchmark operator, I want malformed or unsupported Provider tool semantics to fail during Protocol
    encoding, so that such failures are not misreported as dataset normalization errors.
50. As a benchmark operator, I want Historical Prompt Tokens and Historical Completion Tokens preserved as
    observed facts, so that they are not confused with current-tokenizer measurements.
51. As a benchmark operator, I want Requested Output Limit represented independently from Historical Token
    Usage, so that a past completion length does not silently become a future `max_tokens` value.
52. As a replay user, I want Historical Completion Tokens to affect a future request only through an explicit
    Replay Output Policy or empirical-random policy, so that replay behavior is intentional.
53. As a workload maintainer, I want Workload Construction derived from canonical unit kind rather than a
    configurable WorkloadBuilder Plugin, so that candidate indexing and materialization cannot disagree.
54. As a session workload user, I want source records partitioned only by an explicit Conversation Key policy
    or User Key plus idle-gap policy, so that adjacency and defaults cannot invent Sessions.
55. As a session workload user, I want missing keys or timestamps required by the selected Conversation
    Partition Policy to terminate preparation, so that malformed Sessions are not silently filtered.
56. As a benchmark maintainer, I want Conversation Partition Policy to remain a chassis-owned fixed Module,
    so that a policy with one system meaning does not become a speculative Plugin Slot.
57. As an independent workload user, I want no Conversation Partition Policy applied, so that User Key remains
    an identity fact rather than implicit Session membership.
58. As a benchmark operator, I want exactly three public Generation Mode names: `tokenizer-random`,
    `text-token-random`, and `empirical-random`, so that configuration maps one-to-one to behavior.
59. As a benchmark operator, I want retired generation names rejected with a migration message naming the
    replacement, so that aliases do not preserve ambiguous legacy semantics.
60. As a benchmark operator, I want each Generation Mode to have a strict discriminated settings model, so
    that unknown and inapplicable generation fields fail during configuration assembly.
61. As a workload designer, I want typed constant, uniform, normal, lognormal, Poisson, Zipf, weighted, and
    bounded-mixture integer distributions, so that random workload intent is explicit and validated.
62. As a workload designer, I want typed conversation-structure and think-time settings where applicable,
    so that session generation does not depend on open-ended dictionaries.
63. As a benchmark operator, I want every random mode to declare `chat`, `completion`, `embedding`, or
    `rerank` as its canonical input kind, so that generation never infers shape from the selected Protocol.
64. As a benchmark operator, I want tokenizer-random to forbid a Dataset Source and leave Loader and Profile
    Slots unbound, so that source-free generation does not fabricate raw rows.
65. As a benchmark operator, I want text-token-random to require a Dataset Source, Loader, Profile, and
    tokenizer, so that source text is interpreted canonically before token generation.
66. As a benchmark operator, I want text-token-random to extract only ordered textual canonical model input,
    so that IDs, timestamps, usage, Historical Responses, tools, metadata, and media never enter its corpus.
67. As a benchmark operator, I want text-token-random to fail when canonical extraction and tokenization
    produce no usable tokens, so that it cannot generate empty workload data.
68. As a benchmark operator, I want deterministic ordinal-to-window mapping for text-token generation, so
    that worker count cannot move token windows between output units.
69. As a benchmark operator, I want empirical-random to require a Dataset Source, Loader, Profile, and
    tokenizer, so that empirical learning never interprets raw rows directly.
70. As a workload designer, I want empirical generation to model roles, message ordering, Session and Turn
    structure, system prompts, tool use, semantic segment lengths, token features, and correlations, so that
    generated workloads resemble source structure rather than independent length histograms.
71. As a workload designer, I want bounded joint examples or structural archetypes preserved, so that
    independent marginals are not recombined into impossible requests.
72. As a workload designer, I want empirical input features computed from canonical model input with the
    current resolved tokenizer, so that Historical Prompt Tokens do not replace current-tokenizer facts.
73. As a workload designer, I want generative Requested Output Limit distributions learned only from
    Historical Completion Tokens, so that retokenized responses, ratios, and defaults cannot fabricate
    evidence.
74. As a workload designer, I want missing completion evidence to fail generative empirical preparation, so
    that output behavior is not guessed.
75. As an embedding or rerank user, I want empirical generation to require no completion distribution, so
    that non-generative inputs do not acquire output-token settings.
76. As a workload designer, I want missing optional structures such as system prompts or tools represented as
    zero-occurrence observations, so that valid simple datasets remain usable.
77. As a session workload user, I want source records partitioned before the Empirical Workload Model is
    built, so that the model receives explicit membership and Turn order rather than guessing adjacency.
78. As a session workload user, I want generated records to carry stable conversation keys and Turn ordinals,
    so that they do not run Conversation Partition Policy a second time.
79. As a session workload user, I want one complete generated Session assigned to one worker job, so that
    shared Session state is never split across processes.
80. As a benchmark operator, I want generated chat and completion output lengths mapped to Requested Output
    Limit rather than Historical Completion Tokens, so that generated data never claims an execution occurred.
81. As an embedding or rerank user, I want `requested_output_tokens` rejected, so that non-generative inputs
    cannot carry meaningless limits.
82. As a benchmark operator, I want generated input token counts recorded as exact Prepared Input Token Count
    facts under the resolved tokenizer, so that they remain distinct from source-observed usage.
83. As a performance engineer, I want random generation to use a bounded process pool, so that tokenizer-heavy
    preparation can use multiple CPUs without unbounded memory growth.
84. As a performance engineer, I want each worker to initialize its tokenizer once and process bounded ordinal
    batches, so that repeated model initialization and excessive IPC do not dominate generation.
85. As a reproducibility user, I want each independent unit or complete Session random stream derived from
    global seed plus stable unit ordinal, so that workers never share or duplicate random state.
86. As a reproducibility user, I want generated batches merged by ordinal, so that process completion order
    cannot change Prepared Dataset order.
87. As a reproducibility user, I want identical output and order for one worker and multiple workers, so that
    effective concurrency affects speed only.
88. As a benchmark operator, I want worker failure to terminate preparation and roll back partial output, so
    that incomplete generated datasets cannot be published.
89. As a memory reviewer, I want CPU and Dataset memory budget to bound workers and in-flight batches, so that
    one tokenizer instance per process remains safe.
90. As a benchmark maintainer, I want no public generation worker knob, Planner abstraction, tokenizer thread
    matrix, Generator Slot, or random Plugin, so that concurrency remains an internal implementation detail.
91. As a benchmark operator, I want every Route to converge on one bounded Canonical Record Sink, so that all
    later preparation behavior has one input contract.
92. As an audit consumer, I want detection evidence, Normalization Rejections, generation statistics,
    diagnostics, and provenance stored independently from workload records, so that facts do not pollute
    model input.
93. As a media workload user, I want canonical records to preserve Media Locators without acquiring
    unselected media, so that media cost follows Selection rather than the full Dataset Selection Scope.
94. As a media workload user, I want selected media localized during Workload Materialization and validated by
    the chosen Protocol's capabilities, so that a Prepared Dataset remains Protocol-independent.
95. As a benchmark operator, I want DatasetPreparer to own transactional staging, cache publication, atomic
    result publication, rollback, and Plugin cleanup, so that partial results never become observable.
96. As a benchmark operator, I want `PreparedDatasetRef` to locate the prepared result with the minimum storage
    and schema information needed to open it, so that callers do not depend on a central Dataset Manifest.
97. As an audit consumer, I want counts, rejections, diagnostics, and Run Provenance to remain independent
    facts, so that `PreparedDatasetRef` does not become another all-in-one manifest.
98. As a benchmark operator, I want Profile Detection to run before a Prepared Dataset cache lookup, so that a
    newly introduced ambiguity cannot be hidden by an older cached result.
99. As a benchmark operator, I want Prepared Dataset caching keyed only by normalized startup configuration,
    Dataset Resource Locator, and global seed, so that caching remains simple and private.
100. As a benchmark operator, I want an explicit way to bypass or clear Prepared Dataset cache reuse, so that I
    can force fresh preparation when external inputs may have changed.
101. As an audit consumer, I want a cache hit described only as best-effort reuse, so that it is not mistaken
    for proof that files, Plugins, tokenizers, dependencies, or code are unchanged.
102. As a reproducibility user, I want the same startup configuration, dataset, installed program and
    dependencies, and global seed to produce the same output, so that reproduction has a clear operational
    precondition.
103. As a benchmark maintainer, I want no Generation Source Manifest, Dataset Manifest, Preparation
    Fingerprint, resolved lockfile, content-hash invalidation, or replacement proof object, so that
    reproducibility does not impose disproportionate architecture complexity.
104. As a benchmark operator, I want static canonical input-kind and Protocol incompatibility rejected before
    a Trial starts, so that impossible Runs fail without target traffic.
105. As a benchmark operator, I want record-specific Protocol incompatibility to raise a terminal encoding
    error immediately before transmission, so that it is not a normalization failure or target failure.
106. As a Protocol author, I want request-body conversion to consume only canonical or prepared workload
    structures, so that Protocol code never imports Profiles or reads source rows.
107. As an Orderer or Selector maintainer, I want complete Workload Candidates after normalization and fixed
    construction, so that ordering and selection never handle raw data or partial Sessions.
108. As a test author, I want DatasetPreparer to be the primary behavior seam, so that Route topology, cache,
    generation, and persistence tests survive internal refactors.
109. As a Plugin author, I want isolated Loader and Profile conformance tests, so that an external distribution
    can prove its Definitions work without depending on private registries.
110. As a Protocol maintainer, I want existing Protocol encoder tests to remain the compatibility seam, so that
    Provider correctness is verified where request bodies are actually constructed.

## Implementation Decisions

- Dataset preparation is owned by one deep `DatasetPreparer` Module. Its Interface accepts resolved
  preparation inputs and produces a `PreparedDatasetRef` plus independent preparation facts.
- Dataset Preparation Route is a private closed tagged union with source-dataset, tokenizer-random,
  text-token-random, and empirical-random variants.
- Route is derived from Dataset and Generation configuration. There is no public Route selector.
- Route topology is flat and fixed. Private helpers do not become nested Routes, configurable stages, cache
  nodes, or provenance nodes.
- The internal hierarchy is Route to Slot to Plugin. Route is not a Plugin and does not provide an extension
  point.
- Configuration assembly is two-phase. Dataset Preparation Intent may contain automatic binding requests;
  Resolved Route contains concrete bindings and fixed settings only.
- Resolved Slot Binding retains the Slot, discovered typed Definition, and validated settings. It does not
  retain a live instance or become a fingerprint, lock, or separate cache identity.
- Stateful Plugin instances are created and closed within one DatasetPreparer execution.
- Loader and Dataset Compatibility Profile are the only dataset preparation Plugin Slots.
- Loader and Profile Definitions are discoverable from separate fixed Python entry-point groups and may be
  supplied by repository-external distributions.
- Plugin catalogs reject duplicate identities and invalid Definitions and freeze before binding resolution.
- Each Definition owns a strict settings model. Host configuration uses a small envelope containing `kind`
  and `settings` rather than a centrally compiled union or untyped mapping.
- Automatic Loader and Profile requests are resolver intent, not Plugin identities. Detection fills the
  target Slot and does not occupy or nest another Slot.
- Loader accepts a Resource Locator, owns source acquisition and physical decoding, and returns bounded or
  memory-mapped Arrow batches plus physical source facts.
- Local, HuggingFace, and ModelScope implementations satisfy the same Loader Interface. Hub Loaders may use
  local SDK cache or download when absent; download is not a separate public Slot.
- Automatic Loader resolution uses fixed Local, HuggingFace, and ModelScope stages. Only not-found or
  unavailable advances between Provider stages.
- Recognition followed by acquisition, integrity, schema, or read failure is terminal. An explicit or
  existing local source is not reinterpreted as another source kind after failure.
- Multiple applicable Loaders in one stage are ambiguous. Explicit Loader binding bypasses automatic choice
  but still validates applicability.
- Loader cannot interpret dataset semantics, invoke a Profile, normalize records, construct workload units,
  or encode a Protocol request.
- Each Profile Definition owns identity, version, strict settings, typed capabilities, compatibility probe,
  and sole Record Normalizer factory.
- Profile is a schema and semantic compatibility contract, not a dataset identity. Compatible datasets reuse
  the same Profile.
- Profiles may expose narrow typed settings for schema variants that preserve semantics. Host-owned generic
  mapping DSLs are not introduced.
- A Profile has no YAML registration requirement. Code-defined Definition is authoritative; generated docs,
  examples, and conformance fixtures consume it.
- Profile Detection constructs one immutable bounded Dataset Probe and gives the identical value to every
  installed candidate.
- Dataset Probe contains only host-selected source identity, physical format, selected-file facts, Arrow
  schema, deterministic samples, and truncation facts needed for detection.
- Profile probes are pure functions and return `MATCH`, `INCONCLUSIVE`, or `NO_MATCH` with stable reason codes
  and payload-free structured evidence.
- Automatic Profile resolution succeeds only for exactly one `MATCH`. There is no confidence score, priority,
  best match, or sole-`INCONCLUSIVE` selection.
- Explicit Profile selection takes precedence. `NO_MATCH` fails before normalization; `MATCH` or
  `INCONCLUSIVE` may proceed to authoritative full validation.
- Normalization failure is terminal and never retries detection or falls back to another Profile.
- Profile Detection executes before Prepared Dataset cache lookup. Detection evidence remains an independent
  diagnostic and is not semantic cache validation.
- Record Normalizer is the only raw-to-canonical semantic port. It consumes Arrow batches and emits canonical
  Arrow batches plus Normalization Rejections.
- No raw row, source schema, Profile object, raw wrapper, or normalized source JSON crosses Record Normalizer
  output.
- Normalization preserves model input content, Content Part order, tool structure, identity, partition facts,
  historical facts, request controls, and source order required by later preparation.
- Normalization does not validate Provider-specific message, tool, media, or request-body correctness.
- Intentional Profile filters emit one persisted Normalization Rejection per source record. Unexpected errors
  terminate preparation.
- OpenAI Messages has one fixed required mapping: `id` to source request identity, `messages` to canonical
  model input, `usage.prompt_tokens` and `usage.completion_tokens` to Historical Token Usage, `token_name` to
  User Key, and `created` to source timestamp.
- Every OpenAI Messages required field is present and valid on every record. Source request identities are
  nonempty and unique within the Dataset Selection Scope.
- OpenAI Messages uses no `or` or alias fallback. `request_body`, `response_body.usage`, `user_id`,
  `created_at`, source reference, and generated stable IDs cannot replace required fields.
- Optional OpenAI Messages `tools` is canonical request input. Optional `response_body_content` is Historical
  Response. Absence does not trigger fallback.
- Historical Prompt Tokens and Historical Completion Tokens are immutable observed facts. Requested Output
  Limit is a separate future request control.
- Historical Completion Tokens become a Requested Output Limit only through an explicit Replay Output Policy
  or the selected empirical-random output policy.
- Tool Definitions, Tool Calls, and Tool Results use lossless protocol-independent carriers. Protocols own
  wire-specific validation and encoding.
- Workload Construction is a fixed Module selected uniquely from canonical unit kind. There is no public
  builder configuration or WorkloadBuilder Plugin Slot.
- Conversation Partition Policy is a fixed Module applied only to source-derived canonical records for a
  session workload when membership is not already explicit.
- Conversation Partition supports explicit Conversation Key and explicit User Key plus idle-gap policies.
  Required missing identity or timestamp is terminal.
- Generated Sessions already contain stable conversation membership and Turn ordinals and are not
  repartitioned. Workload Construction still validates their coherence and identity uniqueness.
- User Key remains separate from Conversation Key. Independent workloads may retain User Key without forming
  Sessions.
- Source-dataset Route is Loader to Profile to Record Normalizer to canonical sink, optional source
  conversation partition, and fixed Workload Construction.
- Tokenizer-random Route is resolved tokenizer to Random Generator to canonical sink and fixed Workload
  Construction. It has no Dataset Source, Loader, Profile, or Record Normalizer.
- Text-token-random Route is Loader to Profile to Record Normalizer to canonical model-input text extraction,
  tokenizer/token stream, Random Generator, canonical sink, and fixed Workload Construction.
- Empirical-random Route is Loader to Profile to Record Normalizer to Route-local canonical staging,
  source Conversation Partition when needed, Empirical Workload Model, Random Generator, canonical sink, and
  fixed Workload Construction.
- Public Generation Mode accepts exactly `tokenizer-random`, `text-token-random`, and `empirical-random`.
  Retired names produce migration errors rather than aliases.
- Source-free generation is selected only by `dataset.generation.kind`. Empty path is invalid, and absence of
  both a source and generation is invalid.
- Every random mode requires a tokenizer and explicitly declares canonical `input_kind` as chat, completion,
  embedding, or rerank.
- Every Generation Mode owns a strict discriminated configuration model. Shared fields exist only where
  meaningful, and input-kind-specific fields reject invalid combinations.
- Integer distributions and conversation settings are typed nested unions rather than open dictionaries.
- Random Generator directly creates the declared canonical ModelInput and never fabricates an OpenAI source
  record or Historical Token Usage.
- Generated chat and completion output distribution is named `requested_output_tokens` and produces Requested
  Output Limit. Embedding and rerank reject this setting.
- Generated input length is exact Prepared Input Token Count under the current tokenizer.
- Canonical Text Extractor visits textual model input only, in record, message, and Content Part order. It
  excludes identities, timestamps, partition keys, usage, Historical Responses, tools, metadata, and media.
- Empirical Workload Model is bounded, typed, versioned, execution-local, and not independently persisted or
  cached.
- Empirical modeling retains correlated structure, semantic segment lengths, current-tokenizer features,
  system/user/assistant/tool patterns, Session and Turn structure, and bounded joint archetypes.
- Empirical input features use canonical model input and the current tokenizer. Historical Prompt Tokens
  remain comparison facts only.
- Generative empirical output evidence uses Historical Completion Tokens only. Missing evidence is terminal;
  retokenized response, input ratio, and default fallbacks are forbidden.
- Random generation executes stable ordinal batches in a bounded process pool. Each worker initializes one
  tokenizer and handles bounded work.
- A complete independent request or Session derives random state from global seed plus stable unit ordinal.
  Worker index, completion order, and shared RNG state never participate.
- A complete Session remains in one worker job. Returned batches merge in ordinal order.
- Text token windows map deterministically from unit ordinal. Empirical sampling uses unit-specific random
  state against one immutable model.
- CPU and Dataset memory budget bound effective process count and in-flight batches. Effective concurrency is
  diagnostic, not semantic or public configuration.
- Worker failure terminates preparation and rolls back partial staging. No Planner Module, Generator Slot,
  concurrency Plugin, or tokenizer thread capability matrix is introduced.
- Tokenizer is a resolved resource dependency, not a Slot or Plugin. Local, Hub, or bundled acquisition is
  internal to the fixed tokenizer resource implementation.
- Canonical Record Sink receives canonical Arrow batches only, owns bounded staging, and hands data to fixed
  Workload Construction.
- Preparation Journal receives independent rejection, detection, generation, diagnostic, and provenance
  facts without mixing them into canonical workload records.
- Media Locator remains canonical data. Selected media is localized during Workload Materialization, not
  while ingesting the entire candidate universe.
- DatasetPreparer owns the preparation transaction, atomic publication, cache reuse, rollback, and scoped
  Plugin instance cleanup.
- `PreparedDatasetRef` carries only the reference, store location, and canonical schema header necessary to
  open a Prepared Dataset.
- Counts, Normalization Rejections, diagnostics, detection evidence, generation statistics, and Run Provenance
  are independently persisted facts rather than one central Dataset Manifest.
- Prepared Dataset cache is a private best-effort optimization keyed only from normalized startup
  configuration, Dataset Resource Locator, and global seed.
- Prepared cache does not use content, Plugin, tokenizer, dependency, code, Route, schema, or algorithm
  fingerprints and does not prove sameness. Operators can bypass or clear it.
- Provider SDK Runtime Artifact cache may retain revision and byte-integrity metadata for downloaded files.
  That physical cache metadata is not Prepared Dataset identity or reproducibility proof.
- Reproducibility is an operational precondition: startup configuration, dataset, installed program and
  dependencies, and global seed must be the same. The system guarantees deterministic algorithms for those
  inputs but does not verify environmental sameness.
- No Generation Source Manifest, central Dataset Manifest, Preparation Fingerprint, resolved lockfile,
  content-hash invalidation, or equivalent proof object is created.
- Prepared Dataset precedes Orderer, Selector, allocation, Workload Materialization, Protocol request-body
  encoding, and Trial execution.
- Run assembly validates static canonical input-kind compatibility before a Trial. Protocol encoder validates
  record-specific compatibility immediately before transmission and raises a terminal encoding error.
- Protocol incompatibility never causes renormalization, Profile fallback, a Normalization Rejection, or raw
  source reinterpretation.

## Testing Decisions

- The primary test seam is the `DatasetPreparer` Interface. Tests supply strict configuration, local or fake
  resources, installed Definition catalogs, and fixed tokenizer adapters, then assert `PreparedDatasetRef`,
  Canonical Workload Records, Workload Candidates, preparation facts, errors, publication, and cleanup.
- Route tests exercise source-dataset, tokenizer-random, text-token-random, and empirical-random through
  DatasetPreparer. Tests do not call private Route helpers or assert the internal tagged-union representation.
- Loader and Profile Definition Interfaces are the only extension conformance seams. An isolated test
  distribution must prove repository-external entry-point discovery, strict settings validation, duplicate
  rejection, Definition validation, and execution without central literals.
- Loader conformance tests assert Resource Locator applicability, bounded Arrow output, physical facts,
  cancellation, and terminal failure behavior. They do not assert private SDK adapter classes.
- Profile conformance tests assert identical Dataset Probe input, three-state evidence, strict settings,
  canonical Arrow output, Normalization Rejections, and the no-I/O probe contract.
- Protocol encoders remain the compatibility test seam. Tests assert actual request-body behavior for
  canonical chat, completion, embedding, rerank, tools, and media, including terminal incompatibility errors.
- CLI and configuration tests cover strict envelopes, auto versus explicit binding, Route-derived required
  fields, canonical Generation Mode names, retired-name migration errors, and unknown or inapplicable fields.
  They do not duplicate normalization or generation semantics already covered through DatasetPreparer.
- Reuse the existing Prepared Dataset lifecycle and Arrow lifecycle tests as prior art for atomic publication,
  bounded storage, release, cleanup, and the highest preparation seam.
- Reuse existing dataset Plugin assembly tests as prior art for frozen catalogs and strict binding, replacing
  assertions tied to the mandatory Reader/Normalizer/Builder triple.
- Reuse existing batch Normalizer and Profile recipe tests as fixture sources, but move supported behavior to
  Profile Definition conformance or DatasetPreparer tests and delete tests that require Reader wrapping.
- Reuse existing local format, directory, official SDK loading, resource locator, memory, and cache lifecycle
  tests for Loader behavior through the new seam.
- Reuse existing synthetic token, synthetic conversation, token-corpus, and empirical generation tests as
  behavioral prior art, replacing synthetic Reader and source-descriptor assertions with Route-level output.
- Reuse existing Protocol request assembly and OpenAI Protocol tests for static input-kind and record-specific
  request-body validation.
- Add sanitized fixtures for the exact OpenAI Messages required fields and optional tools and Historical
  Response. Fixtures must not depend on a developer-local external dataset.
- Test each required OpenAI Messages field for exact mapping, invalid value failure, no aliases, no stable-ID
  fallback, unique source identity, preserved message order, preserved tool structure, and independent
  Historical Response.
- Test that canonical serialization contains no raw wrapper or source-field paths and that modules after
  normalization cannot import Profiles or Record Normalizers.
- Test every intentional filter as a persisted Normalization Rejection and distinguish it from terminal
  parsing, schema, and execution failures.
- Test auto Profile outcomes for one match, no match, multiple matches, only inconclusive, explicit no-match,
  and a normalization failure after a bounded match. Candidate evidence must exclude source payloads.
- Test deterministic stratified probe limits and identical probe input across built-in and external Profiles.
- Test compatible Profile settings variants without allowing row-level `or` fallback or semantic remapping.
- Test source, text-token, and empirical Routes with automatic and explicit Loader/Profile bindings. Test
  tokenizer-random with both Slots absent.
- Test configuration matrices for required/forbidden Dataset Source, tokenizer, Profile, Loader, input kind,
  output distribution, conversation settings, and mode-specific settings.
- Test canonical text extraction order and exclusion of identities, timestamps, usage, Historical Responses,
  tools, structured metadata, and media. Empty token streams fail.
- Test Empirical Workload Model correlations, system prompt and role lengths, tool-use patterns, Session and
  Turn structure, bounded samples, tokenizer-derived input features, and completion-only output evidence.
- Test missing Historical Completion Tokens for generative empirical modes and their irrelevance for
  embedding and rerank.
- Test generated chat/completion Requested Output Limits and assert generation emits no Historical Usage.
  Test embedding/rerank rejection of output-limit settings.
- Test generated Sessions carry stable membership and ordinals, remain in one worker job, skip source
  partitioning, and still pass fixed Workload Construction validation.
- Verify identical canonical records and order for one and multiple generation workers under the same seed.
  Test deterministic text windows, bounded in-flight batches, tokenizer initialization per worker, worker
  failure rollback, and no deadlock.
- Do not assert process scheduling, worker completion order, private queues, private staging schema, registry
  storage, or internal helper call counts.
- Test best-effort cache reuse for identical normalized startup configuration, Dataset Resource Locator, and
  global seed, and cache misses when any of those inputs change.
- Do not add source-mutation, content-hash, dependency-fingerprint, Plugin-fingerprint, tokenizer-fingerprint,
  or semantic cache validation tests that imply stronger guarantees.
- Retain Provider Runtime Artifact integrity tests separately; they verify acquired bytes, not Prepared Dataset
  identity.
- Test static input-kind mismatch before target I/O and record-specific Protocol encoding failure immediately
  before transmission. Neither path may reopen raw data or invoke Profile fallback.
- Test bounded memory at Loader, canonical sink, empirical model, process pool, and publication behavior. Keep
  performance thresholds diagnostic unless a separate qualification artifact declares a stable environment.
- Measure before/after random generation throughput as non-gating evidence. Correctness, deterministic output,
  bounded memory, clean failure, and absence of deadlocks are release gates.
- Run focused tests after each implementation ticket, the complete non-E2E suite at Route switchovers and
  final cleanup, and the repository's Ruff, compile, import-boundary, and diff checks.
- Review migrated tests against the chosen Interfaces and delete private Reader, source-descriptor, raw
  wrapper, runtime renormalization, and temporary storage tests that no longer describe supported behavior.

## Out of Scope

- A public `dataset.route`, public Route selector, configurable stage list, nested Route framework, generic DAG
  engine, Route Plugin, or Route provenance tree.
- Loader Detection Plugin, Profile Detection Plugin, Resolver Slot, nested smart-adapter Slot, configurable
  resolver policy, confidence score, priority, or best-match Profile selection.
- Plugin Slots for Record Normalizer, WorkloadBuilder, Conversation Partition Policy, Random Generator,
  Empirical Model Builder, tokenizer runtime, Canonical Record Sink, Preparation Journal, or media store.
- Repository-external random generation algorithms or generation settings as Plugin-owned open mappings.
- A Profile per dataset name when an existing compatibility contract and settings already apply.
- A required YAML manifest or duplicated declarative registry for Loader or Profile Definitions.
- Profile validation of Provider-specific message, tool-call, media, or request-body correctness.
- Raw source access, source-schema fallback, Profile imports, or renormalization after Record Normalizer output.
- Row-level `or` chains, source-field fallback aliases, generated stable identities, or hidden best-effort
  coercion for required OpenAI Messages fields.
- Treating Historical Completion Tokens as Requested Output Limit outside an explicit Replay Output Policy or
  empirical-random output policy.
- Implicit generation from an omitted or empty dataset path, a fourth public Generation Mode, or runtime
  aliases for retired generation names.
- Generated image, audio, or video content; token-based generation supports textual input only.
- Protocol selection or inference during generation and Protocol-specific serialization for text-token
  corpus extraction.
- An independently persisted or cached Empirical Workload Model.
- A public generation worker count, Planner abstraction, tokenizer thread-capability matrix, distributed
  scheduler, or private big-data framework.
- Preparation-time localization of media for unselected candidates or implicit media transcoding.
- A user-authored or system-generated Generation Source Manifest, Dataset Manifest, Preparation Fingerprint,
  resolved lockfile, content identity, source-mutation detector, or equivalent reproducibility proof object.
- Semantic Prepared Dataset cache validation against source contents, installed Plugins, tokenizer snapshots,
  dependencies, code versions, Routes, schemas, or algorithms.
- Treating Provider SDK download-cache metadata as Prepared Dataset identity or Run reproducibility evidence.
- Changing Orderer, Selector, Trial allocation, load execution, result schema, reporting, or target scheduling
  semantics beyond adapting them to consume canonical prepared data.
- Copying external developer-local datasets into repository fixtures, manifests, logs, or persisted result
  facts.

## Further Notes

- Domain vocabulary is defined in [`CONTEXT.md`](../../CONTEXT.md). Accepted decisions are recorded in
  [`docs/adr/`](../../docs/adr/), with ADR-0048 and ADR-0050 authoritative for cache and reproducibility.
- The detailed migration sequence and small-commit outline remain in
  [`docs/datasets/refactor-plan.md`](../../docs/datasets/refactor-plan.md). Ticket generation should use this
  spec for behavior and that plan for safe sequencing.
- The older `.scratch/dataset-loading-chain/spec.md` and its tickets are historical inputs, not authority for
  this feature. In particular, their content-hash, source-mutation, synthetic mode, and older Slot decisions
  are superseded.
- The current code still has the mandatory Reader/Normalizer/Builder plan, generated source descriptors,
  synthetic Reader, raw OpenAI wrapper, runtime Normalizer path, built-in registries, Profile Reader wrapping,
  raw empirical fallback, and single-process generation. Those are migration starting points, not interfaces
  to preserve.
- No production code was changed while producing this spec. The next flow is `/to-tickets`; implementation
  starts only from accepted blocker-aware tickets in fresh contexts.
