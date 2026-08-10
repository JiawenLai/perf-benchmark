# Dataset Preparation Route Refactor Plan

## Problem Statement

Dataset preparation currently assumes that every workload is assembled as exactly one Reader, one
Normalizer, and one WorkloadBuilder. Random generation therefore impersonates physical reading, Profiles
can alter Readers, raw OpenAI records survive normalization, and runtime deserialization may invoke a
dataset Normalizer again. Built-in-only registries, central kind literals, untyped capability dictionaries,
and open-ended generation mappings prevent repository-external Loader and Profile Plugins from owning
their contracts. The empirical and text-token implementations inspect raw values directly, and generation
is single-process despite repeated tokenizer decode and encode work.

The result is a shallow Plugin surface with unclear ownership: physical acquisition, dataset semantics,
generation, workload construction, caching, and protocol encoding leak into one another. It cannot express
a valid source-free preparation without fake Slot bindings, and it cannot guarantee that downstream stages
operate only on canonical workload data.

## Solution

Replace the mandatory Reader/Normalizer/Builder graph with a closed internal Dataset Preparation Route
model. Configuration first becomes a short-lived Intent, Slot requests resolve in Route order, and an
immutable Resolved Route retains only concrete Loader and Profile Bindings plus fixed Module settings.
Routes are internal orchestration, Slots are replaceable seams, and Plugins are concrete Adapters.

Support four flat Routes: ordinary source dataset, tokenizer-random, text-token-random, and
empirical-random. Source, text-token, and empirical Routes use Loader and Profile Slots. A Profile owns
its pure probe, strict settings, typed capabilities, and Record Normalizer factory. Tokenizers are resolved
resources rather than Plugins. Random generation, conversation partition, workload construction, empirical
modeling, canonical storage, and protocol compatibility checks remain chassis-owned fixed Modules.

All Routes converge on a canonical Arrow batch sink and a separate preparation journal. No raw source
representation crosses normalization. Random generation directly constructs the declared canonical input
kind and treats sampled output length as a Requested Output Limit rather than fabricated Historical Usage.
Text-token generation extracts only ordered canonical model-input text. Empirical generation builds a
bounded, versioned workload model from normalized and, when required, partitioned canonical records.

Generation uses stable ordinal batches in a bounded process pool. Each request or complete session derives
its random stream from the global seed and stable unit ordinal; returned batches merge in ordinal order.
Reproducibility is an operational precondition: the same startup configuration, dataset, installed program
and dependencies, and global seed produce the same output. Preparation creates no manifest, fingerprint,
or resolved lock. Prepared caching remains only a best-effort optimization keyed from normalized startup
configuration, the Dataset Resource Locator, and the global seed.

## Commits

1. **Add target-contract characterization fixtures.** Add sanitized fixtures for the exact OpenAI Messages
   source schema and representative completion, embedding, rerank, conversation, tool-use, and media
   records. Assert current public preparation, selection, and protocol behavior without depending on a
   developer-local dataset. Keep the existing implementation unchanged.

2. **Introduce canonical fact vocabulary alongside legacy request fields.** Add typed canonical fields for
   Historical Prompt Tokens, Historical Completion Tokens, Prepared Input Token Count, Requested Output
   Limit, User Key, source timestamps, Historical Response, tool structures, and canonical input kind.
   Provide lossless serialization tests while leaving existing storage readers intact.

3. **Add typed Plugin Definitions and Resolved Slot Bindings.** Introduce immutable Loader and Profile
   Definition contracts, strict settings validation, typed capability models, and execution-scoped instance
   lifecycle. Let each binding retain its Slot, Definition, and validated settings without introducing a
   separate identity or lock object. Adapt the existing registry primitives without switching any Route.

4. **Load repository-external Definitions through entry points.** Discover one Definition per entry point,
   reject duplicate identities and invalid definitions, retain distribution origin and version, and freeze
   discovery before resolution. Add an isolated test distribution proving that an external Loader and
   Profile can be discovered without central literals.

5. **Wrap built-in physical readers as Loader Definitions.** Move local format readers and HuggingFace and
   ModelScope acquisition behind the Loader contract. Preserve local-first resolution, terminal recognized
   failures, bounded Arrow batches, file compatibility rules, and provenance. Keep the legacy Reader
   registry operational during migration.

6. **Implement Loader resolution and ambiguity rules.** Resolve explicit Loader requests directly and
   omitted requests through fixed Local, HuggingFace, and ModelScope stages. Accept only one applicable
   Loader per stage, distinguish unavailable from terminal failure, and freeze a concrete Loader Binding.

7. **Introduce the host-owned Dataset Probe.** Produce one immutable, versioned, bounded, deterministic
   stratified probe from Loader output. Verify identical probe input for all candidate Profiles and ensure
   probes cannot perform I/O, tokenizer work, protocol inspection, or side effects.

8. **Implement Profile discovery and unique auto-detection.** Support explicit Profile Bindings and omitted
   Profile requests. Resolve only one `MATCH`; fail on zero or multiple matches with retained evidence.
   Keep `MATCH`, `INCONCLUSIVE`, and `NO_MATCH` semantics distinct and never retry detection after
   normalization starts.

9. **Implement the exact OpenAI Messages Profile.** Require the single confirmed source mapping for ID,
   messages, prompt/completion usage, token name, and creation time. Preserve optional tools and Historical
   Response losslessly. Remove aliases, stable-ID fallback, request-body wrappers, and historical-token to
   output-limit fallback in the new Profile path.

10. **Migrate remaining built-in Profiles in small families.** First migrate completion, embedding, rerank,
    audio, and production-trace Profiles; then mapped independent datasets; then conversational datasets.
    Give each family typed capabilities, strict settings, pure probes, and canonical batch conformance tests.
    Remove every Profile-owned Reader wrapper as its family switches.

11. **Type all Generation configuration.** Replace open mappings with strict discriminated distribution,
    conversation, and mode settings. Expose only `tokenizer-random`, `text-token-random`, and
    `empirical-random`; emit explicit migration errors for retired names. Require an explicit canonical
    input kind and reject fields that do not apply to that kind.

12. **Add Preparation Intent and flat Resolved Route values.** Derive the four internal Routes without a
    public Route setting. Represent omitted Loader/Profile settings as auto requests only in Intent, resolve
    Slots in dependency order, and freeze concrete Resolved Slot Bindings without live Plugin instances.
    Strictly reject configuration fields that are irrelevant to the selected Route.

13. **Add the canonical sink and preparation journal.** Introduce bounded canonical Arrow ingestion,
    independent Normalization Rejection persistence, detection and generation facts, transactional staging,
    and execution summaries. Keep cache publication and rollback owned by DatasetPreparer.

14. **Run the source-dataset Route through DatasetPreparer.** Execute Loader, Profile Normalizer, canonical
    sink, optional Conversation Partition Policy, and fixed WorkloadBuilder through the new Route. Compare
    prepared workload behavior with existing independent and conversation fixtures before changing callers.

15. **Make Protocol compatibility consume canonical input kinds.** Validate static input-kind compatibility
    during Run assembly and raise a terminal encoding error for record-specific incompatibility before
    network transmission. Ensure Protocol never calls Profile or reads source representations.

16. **Switch ordinary source preparation to the new Route.** Route source-backed CLI and stats workflows
    through DatasetPreparer, migrate cache-hit behavior, and update behavior tests in the same commit. Keep a
    temporary read-only compatibility view for downstream code that still consumes legacy prepared metadata.

17. **Separate PreparedDatasetRef, summary, and facts.** Introduce a minimal reference that locates the
    prepared result and carries only the storage and schema header needed to open it. Move counts,
    rejections, diagnostics, and Run provenance to independent facts, migrate consumers, and remove the
    central Dataset Manifest once no caller uses the compatibility view.

18. **Fix conversation partition and workload construction ownership.** Remove public WorkloadBuilder
    configuration and Plugin registration. Select the fixed builder from canonical unit kind, apply only the
    declared partition policy to source records, and make Orderer and Selector consume complete workload
    units exclusively.

19. **Implement canonical tokenizer-random generation in one process.** Resolve the tokenizer resource,
    generate the declared canonical input type directly, retain exact Prepared Input Token Count, and map
    sampled generative output length only to Requested Output Limit. Do not emit raw rows or Historical Usage.

20. **Implement text-token-random generation.** Reuse Loader/Profile resolution, normalize before extracting
    ordered canonical model-input text, tokenize it into a deterministic source stream, map stable ordinals
    to token windows, and fail when no usable tokens exist. Exclude historical responses, tools, metadata,
    identities, and media from the text source.

21. **Implement the bounded Empirical Workload Model.** Normalize source data, apply source conversation
    partition when required, and build an execution-local typed model of correlated structure, semantic
    segment lengths, token features, tool-use patterns, and historical completion evidence. Record only its
    version, settings, source identity, and statistical summary after generation.

22. **Generate sessions as already-partitioned canonical records.** Assign deterministic conversation keys,
    request identities, turn ordinals, and modeled timing facts. Keep User Key separate, skip a second
    Conversation Partition Policy, and validate generated sessions once in the fixed WorkloadBuilder.

23. **Parallelize Random Generator with stable ordinal processes.** Dispatch bounded ordinal batches to a
    process pool, initialize one tokenizer per process, derive each complete request or session RNG from the
    global seed and ordinal, and merge batches in ordinal order. Prove output invariance across worker counts
    and bound worker and in-flight batch counts by CPU and memory budget.

24. **Switch all generation workflows to Routes.** Route CLI, stats, cache, and examples through canonical
    generation. Delete generated source descriptors, synthetic Reader registration, raw source-token scans,
    and the old empirical parser after parity and migration-error tests pass.

25. **Remove runtime normalization and legacy dataset Slots.** Delete the OpenAI raw request wrapper and
    runtime Normalizer import path. Remove the legacy Reader, Record Normalizer, and WorkloadBuilder graph,
    untyped capability dictionaries, Reader wrapping, and mandatory normalizer/builder configuration after
    every built-in Profile uses Definitions.

26. **Replace semantic cache validation with a best-effort key.** Key internal Prepared Dataset reuse only
    from normalized startup configuration, Dataset Resource Locator, and global seed. Do not hash content or
    fingerprint Plugins, tokenizers, dependencies, code, Routes, or algorithms. Retain effective process
    count, queue high-water marks, throughput, resolved Bindings, Profile evidence, and tokenizer facts only
    as independent diagnostics and provenance, never as cache validation or reproducibility proof.

27. **Update user-facing configuration and extension documentation.** Replace old generation names and
    normalizer/builder examples, document Loader/Profile entry points and exact settings envelopes, describe
    automatic ambiguity errors, and add focused migration guidance without runtime aliases.

28. **Remove transitional compatibility code and run the full qualification suite.** Delete dual schema
    readers, temporary prepared-metadata views, old registries, dead imports, and obsolete tests. Run unit,
    integration, CLI example, import-boundary, cache-lifecycle, memory-bound, and deterministic generation
    suites, then capture a before/after generation throughput benchmark as non-gating evidence.

## Decision Document

- Dataset Preparation Route is an internal closed tagged union and is never public configuration or a
  Plugin extension point.
- Route topology is flat: Route owns fixed steps and Resolved Slot Bindings; private helper functions do not
  become nested Routes or provenance nodes.
- Intent may contain auto requests; Resolved Route contains only concrete immutable Bindings and fixed
  settings. Stateful Plugin instances exist only during DatasetPreparer execution.
- Loader and Profile are the only dataset preparation Plugin Slots. Both support repository-external Python
  entry-point Definitions with strict Plugin-owned settings.
- Loader owns local-first acquisition and bounded physical Arrow reading. It never owns dataset semantics or
  calls a Profile.
- Profile owns detection knowledge and the sole Record Normalizer factory. Normalizer is the only raw-to-
  canonical semantic port, and no raw representation crosses its output.
- Automatic Profile resolution succeeds only for exactly one conclusive match from the common bounded probe.
- OpenAI Messages uses one required source field per canonical fact and preserves optional tools and
  Historical Response without Provider validation.
- Tokenizer is a resolved resource dependency rather than a Plugin Slot. Random Generator and Empirical
  Model Builder are fixed chassis Modules.
- Text-token and empirical Routes use Loader and Profile Slots. Tokenizer-random does not.
- Every random mode declares canonical input kind. Generated output length is Requested Output Limit, never
  Historical Completion Usage.
- Empirical input features use the current tokenizer; generative output-limit evidence uses canonical
  Historical Completion Tokens without fallback.
- Generated sessions already carry explicit membership and do not run Conversation Partition Policy again.
- Random generation uses global seed plus stable unit ordinal in a bounded process pool and merges output in
  ordinal order.
- Reproducibility requires the same startup configuration, dataset, installed program and dependencies, and
  global seed. The system keeps deterministic algorithms but creates no manifest, fingerprint, or resolved
  lock and does not prove environmental sameness.
- Prepared Dataset caching is a private best-effort optimization keyed only from normalized startup
  configuration, Dataset Resource Locator, and global seed; a hit is not provenance or proof of sameness.
- Prepared Dataset precedes Orderer, Selector, allocation, Protocol request encoding, and Trial execution.

## Testing Decisions

- Test observable contracts at Loader, Profile Definition, DatasetPreparer, Prepared Dataset, Protocol, and
  CLI seams. Avoid assertions on private helpers, process scheduling, registry storage, or SQL layout.
- Reuse existing patterns for strict configuration validation, frozen Plugin graphs, local and Hub resource
  resolution, Arrow batch conformance, cache lifecycle, conversation preparation,
  selector chains, and protocol request assembly.
- Add an isolated external-distribution test for entry-point discovery and Definition validation.
- Use sanitized repository fixtures for exact OpenAI Messages fields, optional tools and historical response,
  ambiguous Profile matches, missing required empirical facts, and intentional Normalization Rejections.
- Assert that canonical serialization contains no raw wrapper and that runtime modules cannot import dataset
  Profiles or Normalizers.
- Exercise each Route independently for independent and session unit kinds where supported.
- Verify global-seed output and order are identical with one and multiple generation workers. Test whole-
  session worker ownership, bounded in-flight batches, worker initialization failure, and deterministic
  text-token windows.
- Test that identical normalized startup configuration, Dataset Resource Locator, and seed reuse the same
  best-effort cache entry, while changing any of those inputs misses. Do not add content-mutation or
  dependency-fingerprint tests that imply stronger validation.
- Keep generation throughput measurements non-gating; gate on correctness, deterministic output, bounded
  memory, and absence of deadlocks.
- Run focused tests after each commit and the complete suite at Route switchovers and final cleanup.

## Out of Scope

- A public Route selector, configurable stage list, generic DAG engine, nested Route framework, or Route
  Plugin system.
- Generator, Normalizer, WorkloadBuilder, Conversation Partition, Empirical Model Builder, or tokenizer
  Plugin Slots.
- Repository-external random generation algorithms or an independently persisted Empirical Workload Model
  cache.
- Runtime aliases for retired generation names or source-field fallback chains.
- Profile validation of Provider-specific tool-call wire correctness; Protocol remains responsible.
- Token-generated audio, image, or video inputs and media transcoding.
- Confidence scoring, priority ranking, best-match Profile guessing, or normalization-based redetection.
- Reusing Historical Completion Tokens as an output limit outside the explicitly selected empirical-random
  policy.
- Preparation manifests, Dataset manifests, source descriptors, fingerprints, resolved lockfiles, content-
  hash invalidation, or any new public or private proof object for reproducibility.

## Further Notes

The refactor should use branch-by-abstraction: add target Definitions, Routes, canonical storage, and
DatasetPreparer beside the existing pipeline; switch one Route family at a time; delete legacy code only
after all callers and tests use the new contracts. The local environment has no GitHub CLI, so this plan is
stored in the repository rather than filed as an issue.
