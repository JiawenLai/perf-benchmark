# 03 - Migrate core request Normalizers

**What to build:** Migrate OpenAI Messages, Completions, Embeddings, Rerank, Audio, and Production Trace compatibility into the batch Normalizer contract while preserving their protocol-visible behavior.

**Blocked by:** 02 - Expand Record Normalizer contract.

**Status:** complete

- [x] Every core Normalizer accepts bounded batches and emits one canonical workload schema.
- [x] Request, conversation, token, metadata, redaction, and trace semantics remain unchanged at public seams.
- [x] Unexpected parse or normalization errors terminate preparation; only explicit compatibility filters may reject records.
- [x] Core protocol application tests prove the migrated requests still encode and execute correctly.
- [x] Migrated JSONL and Production Trace runtime paths do not construct a private RawRecord; the compatibility method delegates to the same semantic function until final contraction.
