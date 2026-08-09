# 03 — Establish the Profile Arrow Host Contract

**What to build:** Give external Profiles one stable, bounded Arrow input/output contract that is owned by Dataset Preparation rather than the fixed Loader implementation.

**Blocked by:** 02 — Freeze One Profile Binding.

**Status:** resolved

- [x] The fixed Loader supplies bounded Arrow RecordBatches with aligned source references and source order facts.
- [x] The Profile normalizer contract accepts only host-owned batch/context types and returns canonical Arrow batches plus Normalization Rejections.
- [x] External Profile contracts do not import Loader implementation types or access source files directly.
- [x] Batch row, byte, and memory limits remain enforced while source order stays deterministic.
- [x] A Profile cannot mutate Prepared Dataset storage, Selection, runtime state, target clients, or global configuration.
- [x] Contract tests cover bounded batches, expansion, empty outputs, rejections, malformed outputs, and deterministic order.

## Answer

Dataset Preparation now owns an immutable `ProfileInputBatch` and
`ProfileBatchContext` contract containing typed Arrow data, aligned source facts, and
explicit row, byte, and memory bounds. Profiles stream canonical Arrow batches plus
normalization rejections through `ProfileNormalizationResult`; the host validates
schema, limits, source coverage and counts, rejection identity, and deterministic
ordering before persistence. Built-in Profiles consume that same public contract, and
the canonical Arrow codec is independent of Parquet storage.

Verification: `uv lock --check` (resolved 74 packages),
`uv run ruff check perf_benchmark tests` (passed),
`uv run python -m compileall -q perf_benchmark` (passed), focused Ticket 03 tests
(88 passed in 23.23s), `uv run pytest -q --ignore=tests/e2e` (985 passed, 1 skipped
in 99.41s), and `git diff --check` (passed). The two-axis review against `3418003`
found contract encapsulation, streaming, duplication, Arrow-bound enforcement,
deterministic ordering, and output-accounting issues; all actionable Standards and
Spec findings were remediated before final verification.
