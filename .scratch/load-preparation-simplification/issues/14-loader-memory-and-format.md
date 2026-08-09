# 14 — Unify Loader Memory Budget and Format Resolution

**What to build:** Make fixed Dataset Loading derive bounded batch and file concurrency from one effective Dataset memory budget while retaining predictable local format selection.

**Blocked by:** 03 — Establish the Profile Arrow Host Contract.

**Status:** resolved

- [x] Dataset memory budget governs Arrow batch size, file windowing, Provider streaming buffers, and independently readable file concurrency.
- [x] Worker/file concurrency is derived from memory budget, available CPU, format, and file count rather than exposed as a public tuning setting.
- [x] Public row/byte batch controls are removed unless they demonstrably remain necessary after derivation.
- [x] A single supported local format is inferred automatically for a file or directory.
- [x] A mixed-format directory requires an explicit format and reads only matching files.
- [x] Source order remains deterministic regardless of file concurrency or worker completion order.
- [x] Memory and format tests cover large JSON/JSONL, CSV, Parquet, Arrow, XLSX, directories, and Provider streams.

## Answer

Dataset Loading now derives one immutable loading plan from the effective memory budget,
available CPU, selected format, and selected-file count. The plan bounds Arrow batches,
file windows, DuckDB threads, Arrow/XLSX ordered workers, and the Provider boundary. Provider
SDK rows are consumed one at a time before the host groups them under its derived row and byte
limits, so a row-count batch cannot be materialized ahead of the host memory check.

The public ingest row/byte controls were removed from strict configuration, intents, Routes,
examples, and documentation. Local files and single-format directories infer their format;
mixed directories fail until an explicit format selects only matching files. Local selection
is disk-sorted, metadata-snapshotted before loading, revalidated afterward, and emitted in
stable source order even when independently readable files complete out of order. The loading
plan and source snapshot facts are persisted as payload-free Preparation diagnostics.

The existing disk-backed path index was moved from the retired `datasets.io` boundary to the
dataset package root and all consumers were updated directly; no compatibility module or
fallback remains. Source-free generation and remote Provider sources reject an inapplicable
explicit local format.

Two-axis review found and closed all actionable issues. Standards findings covered the path
index dependency, persisted loading diagnostics, source snapshot validation, Arrow/XLSX worker
concurrency, duplicate path sorting, and strict source-free format validation. Spec findings
covered Provider pre-buffering and incomplete large-format coverage. Final Spec review passed;
the final Standards findings were remediated and verified by the import-boundary and strict
configuration suites.

Verification:

- `uv lock --check`
- `uv run ruff check perf_benchmark tests`
- `uv run python -m compileall -q perf_benchmark`
- focused Loader/config/Profile/preparer/import-boundary/code-size tests: `106 passed`
- `uv run pytest -q --ignore=tests/e2e`: `1029 passed, 1 skipped`
- `PERF_RUN_LARGE_DATA_TESTS=1 uv run pytest -q tests/test_dataset_memory.py`: `3 passed`
- `git diff --check`
