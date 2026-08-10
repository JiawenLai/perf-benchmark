---
status: accepted
---

# Query canonical Parquet with DuckDB

Dataset loading uses DuckDB to scan supported physical source files into Arrow batches, after which the
selected Profile performs the only raw-to-canonical normalization. Workload Construction publishes complete
canonical records and lightweight candidates as a Selection-independent Parquet Prepared Dataset; Selection
then queries those canonical candidate files with DuckDB. Selection never queries raw source fields, reruns a
Profile, or uses the Prepared SQLite layout, preserving the semantic seam while avoiding Python row
materialization and using DuckDB for columnar filtering, ordering, quotas, and demand limiting.

The Prepared Dataset is one immutable directory with fixed `canonical_records.parquet`,
`workload_candidates.parquet`, `candidate_records.parquet`, `normalization_rejections.parquet`, and
`metadata.json` relations. Canonical nested values remain typed Arrow columns rather than an opaque row JSON;
candidate and membership relations remain lightweight so Selection does not scan or duplicate request
payloads.

Selection is published separately as `items.parquet` plus `metadata.json`, containing ordered candidate IDs,
the frozen policy and demand, and integrity facts. DuckDB writes the staged Selection artifact and publication
is atomic; Selection does not use a SQLite database. SQLite remains only in the Result Facts persistence
context, where transactional execution facts and projections require it.
