# 07 - Standard local formats and Selection Scopes

**What to build:** Load local JSON object/array/JSONL, CSV, XLSX, Parquet, and Arrow IPC files and recursive homogeneous directories with automatic physical format selection and schema-safe batching.

**Blocked by:** 02 - Expand Record Normalizer contract; 05 - Unified Dataset and Tokenizer Resource Locator.

**Status:** complete

- [x] A single explicit file is a complete Selection Scope and does not require sibling shards.
- [x] Local suffixes infer format; mixed-format directories fail unless an explicit format selects one subset.
- [x] Directory discovery is recursive and ignores hidden/control files.
- [x] JSON object, array, JSONL, CSV, XLSX, Parquet, and Arrow stream/file IPC all reach the public lifecycle.
- [x] Cross-file schema union fills missing fields with null and allows only lossless compatible promotion.
- [x] Heterogeneous nested JSON values remain lossless through Normalizer input without full-table objectification.
