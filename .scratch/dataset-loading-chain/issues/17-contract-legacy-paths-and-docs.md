# 17 - Contract legacy paths and documentation

**What to build:** Contract the migrated architecture so public configuration, plugins, docs, ADRs, and runtime code expose only Resource Locator, Record Normalizer, native Loading Chain, Orderer, Selector, and bounded supply contracts.

**Blocked by:** 03 - Migrate core request Normalizers; 05 - Unified Dataset and Tokenizer Resource Locator; 06 - Native official-SDK Dataset loading; 07 - Standard local formats and Selection Scopes; 08 - Bounded hash/load concurrency and mutation detection; 09 - Orderer before Selector; 10 - Canonical multimodal preparation and Media Store; 11 - Protocol media capability and request E2E; 12 - Composed Tokenizer Requirement and resolution; 13 - Source Token Stream and Token Corpus Generation; 14 - Dataset-free and Empirical Generation; 16 - Supply calibration and Input Starvation invalidation.

**Status:** complete

- [x] Old `dataset.adapter`, explicit provider/resource-mode/local-only, forced revision, and legacy Hub source forms are rejected rather than aliased.
- [x] RawRecord, old Adapter shell, Hub JSONL rewriting, and unused row-at-a-time paths are removed or isolated from the public contract.
- [x] Physical storage remains internal and no competing user-configurable data plane is exposed.
- [x] CLI help, examples, docs, ADRs, plugin metadata, and manifests use one vocabulary.
- [x] Code-size and import-boundary gates remain green after deletion of duplicate paths.
