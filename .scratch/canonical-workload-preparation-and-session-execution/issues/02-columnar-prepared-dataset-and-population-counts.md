# 02 — Publish a columnar Prepared Dataset and Population Count Ledger

**What to build:** Let operators prepare large canonical datasets with bounded memory and observable population changes. Preparation publishes immutable canonical records, rejection facts, and metadata with DuckDB/PyArrow where relational or batch processing is justified, while all preparation SQLite stores are removed.

**Blocked by:** 01 — Establish the unified Execution Sequence and Workload View contract

**Status:** ready-for-agent

- [ ] Prepared Dataset publication is atomic and contains canonical records, normalization rejections, and low-volume metadata without a prepared SQLite database.
- [ ] Profile-produced Request Projection and Session Membership remain distinct logical relations and are represented without publishing duplicate candidate-universe artifacts.
- [ ] Source scanning, deterministic ordering, filtering, grouping, joins, and canonical identity validation use bounded DuckDB/Arrow processing rather than full Python materialization.
- [ ] Source path discovery has one deterministic ordering path and cleans its task-local DuckDB scratch state on success, failure, and cancellation.
- [ ] Normalization Rejections are written in bounded batches, retain only a bounded in-memory diagnostic sample, and do not persist source payloads.
- [ ] Preparation records and logs source rows, accepted canonical records, rejected records by reason, Request Projection count, Source Session Population, and Executable Session Population.
- [ ] Filtering or Projection changes always log actual before/after counts; malformed data fails terminally instead of silently reducing the population.
- [ ] Preparation memory is bounded by `memory_budget_mb`, batches, and spill rather than total record count; tests cover a large synthetic source and cleanup of all temporary artifacts.
