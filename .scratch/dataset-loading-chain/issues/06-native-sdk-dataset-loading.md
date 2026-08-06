# 06 - Native official-SDK Dataset loading

**What to build:** Load Hub IDs, HuggingFace `save_to_disk`, Hub snapshots, and ModelScope-managed datasets through the owning official SDK when available, preserving native artifacts and emitting bounded batches.

**Blocked by:** 05 - Unified Dataset and Tokenizer Resource Locator.

**Status:** complete

- [x] Hub Dataset IDs download with unique or explicit subset and split selection.
- [x] HF managed layouts use `load_from_disk` or streaming/batch APIs without JSONL materialization.
- [x] ModelScope paths use the official package when installed and preserve native snapshot layout.
- [x] Recognized managed-layout corruption or SDK absence is terminal; inapplicable loaders may delegate.
- [x] Native artifact, resolved revision, SDK version, variant, and cache identity enter provenance.
- [x] Local offline SDK-managed datasets load through the official SDK when its layout is recognized.
