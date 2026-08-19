# 02 — Publish a columnar Prepared Dataset and Population Count Ledger

**What to build:** Let operators prepare large canonical datasets with bounded memory and observable population changes. Preparation publishes immutable canonical records, rejection facts, and metadata with DuckDB/PyArrow where relational or batch processing is justified, while all preparation SQLite stores are removed.

**Blocked by:** 01 — Establish the unified Execution Sequence and Workload View contract

**Status:** resolved

- [x] Prepared Dataset publication is atomic and contains canonical records, normalization rejections, and low-volume metadata without a prepared SQLite database.
- [x] Profile-produced Request Projection and Session Membership remain distinct logical relations and are represented without publishing duplicate candidate-universe artifacts.
- [x] Source scanning, deterministic ordering, filtering, grouping, joins, and canonical identity validation use bounded DuckDB/Arrow processing rather than full Python materialization.
- [x] Source path discovery has one deterministic ordering path and cleans its task-local DuckDB scratch state on success, failure, and cancellation.
- [x] Normalization Rejections are written in bounded batches, retain only a bounded in-memory diagnostic sample, and do not persist source payloads.
- [x] Preparation records and logs source rows, accepted canonical records, rejected records by reason, Request Projection count, Source Session Population, and Executable Session Population.
- [x] Filtering or Projection changes always log actual before/after counts; malformed data fails terminally instead of silently reducing the population.
- [x] Preparation memory is bounded by `memory_budget_mb`, batches, and spill rather than total record count; tests cover a large synthetic source and cleanup of all temporary artifacts.

## Answer

Resolved by the existing columnar preparation implementation and its focused contract tests.
`PreparedDatasetStore` publishes the atomic Parquet/JSON artifact set, validates canonical
identities and explicit workload relations with DuckDB, records population and rejection counts,
and removes staging state on publication failure or cancellation. SQLite is not used for prepared
dataset intermediates. Evidence: `tests/test_columnar_prepared_dataset.py` and
`tests/test_parquet_prepared_artifacts.py` (19 passed on 2026-08-19).
