# 04 — Publish a unified Prepared Workload and bounded Feed

**What to build:** Give Load Execution one immutable, Selection-specific workload containing unified Execution Sequences and selected-only media, with bounded Unit streaming and positional Turn access that never reopens preparation resources.

**Blocked by:** 03 — Select before materialization and freeze Trial Allocation

**Status:** ready-for-agent

- [ ] Prepared Workload is atomically published with Unit ranks, ordered Turn templates, metadata, and optional selected-only media.
- [ ] Unit ranks and selected candidate identity are stored once; Selection metadata and selected identity hash are sufficient for audit without a separate Selection artifact.
- [ ] Ordered Turns are stored in Arrow IPC with stable sequence offsets and ordinals; runtime reads them by memory-mapped position rather than per-Turn DuckDB queries.
- [ ] Workload Feed streams Unit rows in bounded Arrow batches and obeys `prefetch_units` and `prefetch_mb` independently of preparation memory settings.
- [ ] Active runtime state holds only bounded Session position, next ordinal, current Turn, context, timers, and in-flight state rather than every Turn of every active Session.
- [ ] Runtime cannot reopen raw sources, Dataset Profiles, Prepared Dataset candidate relations, Candidate Token Index, or Selection scratch state.
- [ ] Selected protocol capability and media localization failures occur before the Trial starts and reject the complete Sequence.
- [ ] Artifact identity, stable Turn order, bounded RSS, corruption validation, atomic cleanup, and selected-only media behavior have focused tests.
