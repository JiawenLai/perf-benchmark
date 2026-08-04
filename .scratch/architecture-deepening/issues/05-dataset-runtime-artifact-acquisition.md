# 05 — Complete the Dataset Runtime Artifact acquisition slice

**What to build:** Make Dataset Hub materialization use the same Runtime Artifact acquisition interface as Tokenizer while preserving streaming, bounded-memory JSONL materialization and Dataset-specific identity facts.

**Blocked by:** 04 — Complete the Tokenizer Runtime Artifact acquisition slice.

**Status:** resolved

- [x] Implement the Dataset resource adapter against the shared acquisition interface.
- [x] Preserve streaming source consumption, bounded-memory JSONL writing, data-file validation, content hashing, and Dataset compatibility facts.
- [x] Reuse the shared Hub Priority Policy, immutable revision, cache identity, confinement, manifest, atomic publication, cleanup, and structured error behavior.
- [x] Preserve Dataset reader-visible receipt facts while removing manifest-path and cache-layout knowledge from callers.
- [x] Verify HuggingFace and ModelScope fallback, cache reuse, revision mismatch, corruption recovery, and redaction through the public seam.
- [x] Delete duplicated Dataset Hub cache/publication implementation and private cache-layout tests.
- [x] Demonstrate preparation memory remains bounded for increasing streamed input.

## Answer

Dataset Hub preparation now uses the shared acquisition engine through a Dataset-specific adapter and
receipt. JSONL materialization remains one-row-at-a-time with fsync and chunked hashing; reader
dependencies use the verified consumption path rather than cache manifests. Fallback, reuse,
revision change, corruption, confinement, redaction, SDK port, and streaming behavior tests pass.
The Runtime Artifact suite reports 121 passed with only the explicit large-data gate skipped.
