# Lean Workload Preparation for High-Scale Benchmarking

Status: ready-for-agent
Triage: ready-for-agent

## Problem Statement

Benchmark operators need to prepare realistic LLM workloads quickly and run high-concurrency tests without the client becoming the limiting factor. The current load-preparation implementation has a partially migrated architecture: preparation can rediscover Profiles and rebuild component graphs several times; fixed modules are sometimes represented as Plugins; a legacy dataset pipeline remains alongside the canonical preparation path; and memory/cache configuration is not consistently enforced by each stage.

The resulting flow is harder to reason about than necessary. It can mix source Profile capability with a generation Route's final input kind, materialize selected workload before a fixed Trial Allocation is frozen, retain obsolete automatic Profile detection, and preserve generic manifests that do not participate in runtime recovery or artifact validation. These extra mechanisms distract from the benchmark's main purpose: efficiently preparing representative Canonical Workload Records, then executing realistic workloads with bounded client resources.

The tool must support large datasets, very large prompts, and high request concurrency while keeping Workload Preparation, Load Execution, and Result Processing clearly separated. It must remain extensible for source schema compatibility and future AI Gateway protocols without reopening a general-purpose plugin pipeline.

## Solution

Make `WorkloadPreparer.prepare` the single end-to-end preparation seam. It resolves one immutable Preparation Route and its concrete bindings exactly once, produces an immutable Execution Plan, and hands that plan to Load Execution without rediscovery or graph reconstruction.

Dataset Preparation uses a closed set of Routes: source, tokenizer-random, text-token-random, and empirical-random. The only repository-external preparation Slot is the Dataset Compatibility Profile. Dataset Loading, resource acquisition, generation, Workload Construction, Selection, Allocation, media localization, tokenizer resolution, and feed planning are chassis-owned fixed modules. A Route reports its final canonical input kind so protocol compatibility is validated against the produced workload rather than the source Profile's shape.

Preparation remains strict and streaming over the complete Dataset Selection Scope, creates lightweight Workload Candidates, freezes Selection and Trial Allocation, then materializes only selected candidates into a Prepared Workload. Load Execution consumes only bounded, read-only feeds over Prepared Workload artifacts. The prepared dataset cache is deliberately simple: it reuses a complete Prepared Dataset by resource locator, preparation configuration, global seed, Profile identity/version, and fixed preparation contract version; it does not fingerprint source contents, tokenizer contents, machine state, or external distribution origin.

Replace generic run and dataset manifests with specialized persisted facts: sanitized effective configuration, Preparation Execution status, Prepared Dataset/Selection/Prepared Workload identities, selected-ID hash, Trial Allocation, scheduling facts, and diagnostics. Result Processing derives reports and projections from persisted Run Facts, not a generic manifest or a resumable execution plan.

## User Stories

1. As a benchmark operator, I want one `run` workflow to prepare and execute a benchmark, so that I do not need to understand internal Routes, Slots, or artifacts.
2. As a benchmark operator, I want source-backed workloads to require an explicit Dataset Compatibility Profile, so that schema interpretation is never guessed.
3. As a benchmark operator, I want source-free tokenizer-random generation to forbid a Profile, so that generated data does not pretend to have a source schema.
4. As a dataset extension author, I want Profile to be the only external preparation Plugin, so that I can add source compatibility without replacing loading, selection, or execution mechanics.
5. As a dataset extension author, I want a Profile to receive bounded Arrow batches through a stable host contract, so that large datasets remain memory-bounded and the Plugin does not depend on Loader internals.
6. As a dataset extension author, I want strict Profile settings validation after discovery, so that invalid Plugin-specific configuration fails before source processing.
7. As a benchmark operator, I want Profile discovery to run once before preparation begins, so that installed extensions cannot change interpretation during one Run.
8. As a benchmark operator, I want Profile discovery failures to identify the Profile and preparation stage without exposing payload data, so that deployment errors are actionable and safe.
9. As a benchmark maintainer, I want the resolved Profile binding to remain immutable through Preparation and Load Execution planning, so that capability checks, cache reuse, and provenance use one interpretation.
10. As a benchmark operator, I want Dataset Loading to be a fixed Local-HuggingFace-ModelScope module, so that ordinary source acquisition has predictable behavior without Loader Plugins.
11. As a benchmark operator, I want local dataset format inference by default and explicit format only for ambiguous mixed directories, so that common inputs need little configuration.
12. As a benchmark operator, I want one global seed, so that every stochastic behavior is reproducible from one declared value.
13. As a workload designer, I want generation, arrival, think-time, admission, ready selection, and future stochastic Selection behavior to derive isolated streams from the global seed, so that no module-local seed changes one Run's semantics.
14. As a benchmark operator, I want the same effective configuration and global seed to produce the same generated workload and Selection order when supplied resources are unchanged, so that comparisons are repeatable.
15. As a data provider, I want responsibility for source and tokenizer content stability to remain outside the benchmark, so that the tool does not spend preparation time hashing or locking large external resources.
16. As a benchmark operator, I want complete source records to be read, validated, and normalized before execution, so that an invalid unselected record cannot silently change the population.
17. As a benchmark operator, I want intentional Profile filters recorded as payload-free Normalization Rejections, so that excluded data is explainable without retaining prompts or responses.
18. As a benchmark operator, I want unexpected loading, schema, Profile, identity, and resource-limit failures to terminate Preparation, so that a benchmark never silently runs on an unknown subset.
19. As a benchmark operator, I want a Generation Route to expose its final canonical input kind, so that a valid generated embedding or rerank workload is not rejected because its source Profile was chat-shaped.
20. As a benchmark maintainer, I want Workload Construction to own both candidate indexing and materialization, so that independent and Session workload semantics cannot diverge.
21. As a benchmark operator, I want Selection to operate on lightweight Workload Candidates before request-ready payloads are materialized, so that large payloads and media are not prepared unnecessarily.
22. As a benchmark operator, I want a fixed Trial Allocation frozen before selected workload materialization, so that data shortfall is reported before media acquisition, token work, or request construction.
23. As a benchmark operator, I want an adaptive SLO Run to reserve only its bounded worst-case Allocation Envelope and use persisted Trial projections to advance, so that adaptive planning is deterministic and does not reserve an entire concurrency domain.
24. As a benchmark operator, I want token-based Selection to tokenize the complete Candidate universe only when required by its policy, so that ordinary Selection avoids unnecessary tokenizer work.
25. As a benchmark operator, I want Media Locators retained in a Prepared Dataset and selected-only media localization in a Prepared Workload, so that runtime never downloads or transcodes media.
26. As a benchmark operator, I want Load Execution to read only a bounded Workload Feed over a Prepared Workload, so that it never reopens source data, normalizes records, or queries Selection.
27. As a benchmark operator, I want cache reuse to speed repeated preparation while retaining only `reuse` and `run-scoped` policies, so that cache behavior remains predictable.
28. As a benchmark operator, I want an explicit cache-clear command, so that I can release reusable Prepared Dataset storage without TTL, LRU, or background cleanup behavior.
29. As a benchmark operator, I want an incomplete cached artifact to be removed and rebuilt, so that a corrupt cache cannot be selected through fallback behavior.
30. As a result consumer, I want persisted effective configuration, artifact identities, Allocation, scheduling facts, diagnostics, and raw Run Facts, so that Result Processing can explain and reproject a completed Run.
31. As a result consumer, I do not need a generic run manifest or a resumable execution plan, so that persistence remains focused on facts that support reporting and audit.
32. As a benchmark operator, I want fixed modules recorded only through their specialized facts and contract versions, so that they are not misrepresented as repository-external Plugins.
33. As a protocol author, I want the Preparation Route to remain protocol-independent except for explicit final capability validation, so that future AI Gateway support belongs at the Target/Protocol boundary.
34. As an AI Gateway user, I want future gateway routing, model mapping, and authentication to extend Protocol/Target behavior, so that preparation remains unchanged.
35. As a benchmark operator, I want client memory to be bounded by active requests, feed prefetch, queues, batches, and media limits rather than total dataset or token count, so that large datasets and long prompts remain usable.
36. As a benchmark operator, I want a 1M-token request to retain at most its canonical request and one wire body while active, so that the client does not create uncontrolled copies before dispatch.
37. As a benchmark operator, I want high-concurrency Load Execution to use bounded connections, feed queues, and fact-ingestion queues, so that the client remains a trustworthy measurement agent.
38. As a benchmark maintainer, I want tokenizer loading, source scanning, Arrow/DuckDB work, and Profile execution outside the event loop, so that asynchronous scheduling and HTTP execution remain responsive.
39. As a maintainer, I want all obsolete Reader/Normalizer/Builder/Selector/Orderer registries and the legacy preparation path removed after their useful feed, allocation, and media code has been moved, so that there is one authoritative architecture.
40. As a maintainer, I want stale documentation, examples, tests, and configuration fields removed with the retired implementation, so that users and future agents follow the canonical preparation flow.

## Implementation Decisions

- The primary integration and acceptance seam is `WorkloadPreparer.prepare` returning an immutable Execution Plan. It owns preparation-time resolution, preparation artifact acquisition, Trial Preparation, target preflight when required, and the freeze boundary before Load Execution.
- Preparation has two distinct frozen values: a Resolved Preparation Route for source/generation semantics and a Runtime Component Graph for protocol, scheduling, middleware, observers, and result delivery. They are resolved once and carried forward; Load Execution does not reconstruct either graph from configuration.
- Dataset Compatibility Profile is the only preparation Slot. Its Definition has a name, version, capability declaration, strict settings model, and normalizer factory. It has no probe or automatic-detection contract.
- Profile implementation is split into a stable public contract, one discovery catalog, and built-in Profile modules. It receives only bounded host-owned batch input and returns canonical output plus Normalization Rejections. It cannot access Prepared Store, Selection, runtime queues, target clients, or global configuration.
- Dataset Loading is a fixed deep module. It owns local format detection, local-first source handling, the fixed provider chain, bounded batch derivation, and physical provenance. It is not a Slot and is not represented as a Plugin binding.
- Source-backed Routes require an explicit Profile during configuration validation. `tokenizer-random` forbids a source and Profile. `text-token-random` and `empirical-random` require source, Profile, and tokenizer.
- Routes publish a final canonical input kind. Protocol capability validation uses that output kind; source Profile capability is used only to validate that the Route itself is legal.
- Global seed is the only public random seed. Every stochastic module derives a deterministic labeled substream from it. All module-specific seed configuration is removed without compatibility aliases or migration layers.
- Prepared Dataset cache reuse uses a deliberately small key: resource locator, normalized preparation configuration, global seed, Profile name/version, and fixed preparation contract version. It does not hash source content, tokenizer content, machine state, external distribution origin, or package lockfiles.
- The cache keeps only Prepared Dataset artifacts. Selection and Prepared Workload are Run-scoped. Cache policies are `reuse` and `run-scoped`; TTL, LRU, automatic cleanup, and obsolete storage-limit configuration are removed. An invalid cached artifact is deleted and rebuilt; no alternate artifact fallback is attempted.
- Trial Preparation is ordered as: prepare/reuse Prepared Dataset, derive Selection Demand, apply Selection, freeze fixed Trial Allocation or adaptive Allocation Envelope, materialize the selected Prepared Workload, validate selected media and protocol capability, then freeze Feed Plans and Execution Plan.
- Prepared Dataset persists complete canonical records, Candidate facts, membership, and Media Locators. Prepared Workload persists only selected request or Session templates and selected local Media References. Runtime reads only Prepared Workload through a bounded Workload Feed.
- Tokenization is demand-driven. Exact Candidate token facts are computed for the full Candidate universe only when token-based Selection requires them; otherwise token work is selected-only. Exact tokenization failure is terminal; the system does not guess equivalent tokenizers.
- Media localization is selected-only and bounded by effective media limits. Load Execution never downloads, validates, or converts media.
- Generic dataset and run manifest models are removed. Persisted Run Facts retain sanitized effective configuration, Preparation Execution outcome, Prepared Dataset/Selection/Prepared Workload identities, selected-ID hash, Trial Allocation, scheduling contract facts, diagnostics, Logical Requests, Attempts, Sessions, and Result Projections.
- The result schema removes the generic run-manifest column and migrates its needed execution inputs into dedicated facts or existing effective configuration. This is an intentional schema break: old result databases are not migrated or made compatible.
- Preparation Execution remains an independent payload-free lifecycle record. Failures retain stage, status, sanitized error code and summary, and Profile identity when applicable. Cleanup failure is secondary and cannot overwrite the primary failure.
- The CLI keeps `run` as the normal workflow and does not expose Route/Slot commands. It provides explicit cache clearing and retains focused dataset inspection/statistics commands that consume specialized preparation facts.
- Dataset preparation batch sizing derives from one authoritative memory budget, available CPU, input format, and selected file count. Public row-count, byte-count, and worker-count tuning controls are removed unless a retained control demonstrably governs the new path.
- One active Attempt may hold one canonical request and one wire body. No streaming JSON request writer is introduced before profiling proves that request serialization is the client bottleneck.
- Future AI Gateway support extends Target/Protocol semantics only. It does not add preparation Slots or alter Canonical Workload Record, Prepared Dataset, Selection, Allocation, or Workload Feed ownership.
- Legacy preparation registries, compatibility bridges, dead configuration, obsolete tests, and stale documentation are deleted in the same implementation sequence that removes their last caller. Shared feed, allocation, and media utilities are relocated before the legacy package is removed.

## Testing Decisions

- The highest acceptance seam is one end-to-end preparation invocation through `WorkloadPreparer.prepare`, followed by consumption of its frozen Execution Plan by Load Execution. Tests verify observable artifacts, effective configuration, capability outcomes, and fact persistence rather than internal call counts.
- Route tests cover source, tokenizer-random, text-token-random, and empirical-random behavior; explicit Profile requirements; final output input-kind compatibility; strict Profile settings; bounded Arrow input; canonical publication; and payload-free Normalization Rejections.
- Profile conformance tests validate external Definition discovery, stable ordering, strict settings, normalizer contract output, capability declarations, lifecycle cleanup, and sanitised failures. Tests do not couple external Profiles to Loader implementation objects.
- Cache tests cover `reuse`, `run-scoped`, explicit clear, artifact corruption rebuild, key changes caused by locator/config/global seed/Profile version/contract version, and the deliberate absence of source/tokenizer content fingerprint behavior.
- Trial Preparation tests prove Selection Demand and fixed Trial Allocation are frozen before Prepared Workload materialization; test shortfall fails before selected media localization or request construction. Adaptive tests prove only the bounded Allocation Envelope is reserved and persisted projections drive the next point.
- Token and media tests cover complete-universe token indexing only when Selection requires it, selected-only tokenization otherwise, selected-only Media Reference creation, terminal incompatibility, and no runtime source or media I/O.
- Execution handoff tests prove Load Execution uses the exact frozen Runtime Component Graph and Prepared Workload identity from the Execution Plan, with no second discovery or graph construction.
- Result persistence tests prove reporting and projection use effective configuration, dedicated Trial facts, artifact identities, and Persisted Run Facts after removal of the generic manifest field; no resume or replay capability is introduced.
- CLI tests cover explicit Profile validation, removed legacy configuration rejection, global-seed-only configuration, `reuse`/`run-scoped`, cache clear, and no public Route/Slot control surface.
- Performance tests are local and repeatable. They measure bounded RSS during complete large-dataset preparation, cache-hit startup, 1M-token request construction and serialization, 1000-plus concurrent bounded feed/client/fact ingestion, and event-loop lag. Real model and AI Gateway tests remain optional external integration coverage and are not client-performance gates.
- Existing preparation, allocation, feed, lifecycle, cache, tokenization, protocol, async-runtime, and result-projection tests are prior art. Tests tied solely to the deleted legacy pipeline are removed only after equivalent behavior is covered at the new preparation seam.

## Out of Scope

- Hashing, pinning, or otherwise proving source-data or tokenizer-content reproducibility.
- Machine-environment fingerprints, package lockfile provenance, or external Plugin distribution-origin tracking.
- Generic preparation DAGs, configurable stage lists, Loader/Generator/Tokenizer/Construction/Selection Slots, or a general Plugin lifecycle framework.
- Automatic Profile detection, probes, score/rank selection, Profile fallback, or compatibility aliases for retired configuration.
- Execution resume, replay from result persistence, or reconstituting external preparation dependencies from stored results.
- TTL, LRU, background cache eviction, automatic cache invalidation from source mutation, or cache migration.
- A streaming JSON request writer before measured evidence shows ordinary bounded request serialization is the limiting client cost.
- Concrete New API or other AI Gateway configuration before a real Target/Protocol integration is requested.
- Real target-service throughput as a gate for local client performance qualification.

## Further Notes

- The architecture intentionally favors a small number of deep modules over uniform Plugin treatment. A Plugin exists only where repository-external semantics must evolve independently: source schema compatibility through Profile.
- The reproducibility contract is operational: supplied resources are the provider's responsibility, while the benchmark guarantees deterministic use of one effective configuration and one global seed.
- Artifact identity is retained for same-Run input integrity, not as a full dependency lockfile. Prepared Dataset, Selection, Prepared Workload, and Allocation must agree before Load Execution starts.
- Any implementation that removes the generic run-manifest field changes the SQLite result schema. The repository's no-backward-compatibility rule applies: incompatible existing result databases fail rather than being migrated.
