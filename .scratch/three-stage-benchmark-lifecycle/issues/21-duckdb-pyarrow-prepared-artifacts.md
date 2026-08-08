# 21 — DuckDB/PyArrow Prepared Dataset and Workload

**What to build:** 用户可以从 Parquet、CSV、JSON 等数据文件得到完整的 Prepared Dataset，并只为所需候选生成可共享的 Prepared Workload templates。

**Blocked by:** 20 — Canonical Trials Configuration and Minimal Closed-loop Run

**Status:** resolved

- [x] Dataset Loading 通过固定 DuckDB/PyArrow Module 读取文件并输出 bounded Arrow batches，不暴露 loader/plugin 选择层。
- [x] Prepared Dataset 覆盖完整 Dataset Selection Scope，保存 Canonical Workload Records、Candidates 和后续 Selection 所需事实。
- [x] Prepared Dataset 与 Prepared Workload artifact 使用 Parquet，结果事实仍由 SQLite 保存。
- [x] Workload Construction 只对选中 Candidates 生成 allocation-independent request/session templates，不生成最终 HTTP body。
- [x] 未选中的 source records 仍参与 canonical validation；准备阶段不重新打开 source 文件。
- [x] 大数据集测试证明 batch、临时状态和 materialization 内存有界。

## Answer

Implemented the fixed DuckDB/PyArrow loading and Parquet artifact boundary. Local CSV, JSON/JSONL,
Parquet, Arrow IPC, and XLSX sources now scan through one bounded `DatasetLoader`; the public Dataset configuration no
longer exposes loader/plugin selection. Prepared Dataset publication is an immutable directory containing
`canonical_records.parquet`, `workload_candidates.parquet`, `candidate_records.parquet`,
`normalization_rejections.parquet`, and `metadata.json`. Canonical records retain typed scalar facts and
structured input serialization plus typed path/kind/value Arrow relations for dynamic nested facts. Candidate membership,
rejection reads, and Selection stream directly through DuckDB without reopening source files or staging a
Selection SQLite database. Local acquisition publishes stat integrity facts; HuggingFace and ModelScope
locators require and publish a frozen revision.

Selection materialization now publishes a selected-only Prepared Workload directory containing
`units.parquet`, `turns.parquet`, and `metadata.json` (plus selected media when required). The feed validates
and reads only this Parquet artifact; result facts remain SQLite-backed. Artifact identities include metadata,
Parquet bytes, and media files, and both canonical and workload row groups are written with fixed bounded
batches. The Prepared Workload artifact module owns its private staging schema and publication interface.

Verification: `10 passed` in `tests/test_parquet_prepared_artifacts.py`, including wide-row rejection,
small/large Python-memory and native-RSS staircases, and frozen remote provenance; Ruff, Python compilation,
lock validation, and `git diff --check` pass.
The full pre-existing suite cannot collect because ticket 20 and this ticket intentionally removed legacy
trial-planner and loader-plugin exports still imported by retired tests.
