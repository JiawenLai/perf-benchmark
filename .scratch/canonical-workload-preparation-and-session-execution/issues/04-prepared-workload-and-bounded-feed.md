# 04 — Publish a unified Prepared Workload and bounded Feed

**What to build:** Give Load Execution one immutable, Selection-specific workload containing unified Execution Sequences and selected-only media, with bounded Unit streaming and positional Turn access that never reopens preparation resources.

**Blocked by:** 03 — Select before materialization and freeze Trial Allocation

**Status:** resolved

- [x] Prepared Workload is atomically published with Unit ranks, ordered Turn templates, metadata, and optional selected-only media.
- [x] Unit ranks and selected candidate identity are stored once; Selection metadata and selected identity hash are sufficient for audit without a separate Selection artifact.
- [x] Ordered Turns are stored in Arrow IPC with stable sequence offsets and ordinals; runtime reads them by memory-mapped position rather than per-Turn DuckDB queries.
- [x] Workload Feed streams Unit rows in bounded Arrow batches and obeys `prefetch_units` and `prefetch_mb` independently of preparation memory settings.
- [x] Active runtime state holds only bounded Session position, next ordinal, current Turn, context, timers, and in-flight state rather than every Turn of every active Session.
- [x] Runtime cannot reopen raw sources, Dataset Profiles, Prepared Dataset candidate relations, Candidate Token Index, or Selection scratch state.
- [x] Selected protocol capability and media localization failures occur before the Trial starts and reject the complete Sequence.
- [x] Artifact identity, stable Turn order, bounded RSS, corruption validation, atomic cleanup, and selected-only media behavior have focused tests.

## Answer

Resolved by the immutable Prepared Workload publication and bounded feed path. Selected
Execution Sequences are atomically published as dense-ranked `units.parquet`, positional
`turns.arrow`, `metadata.json`, and optional selected-only media. The workload identity embeds
Selection audit metadata and the selected identity hash; runtime opens only that published
artifact, streams Units through independently bounded count/byte prefetch, and memory-maps Turns
by stable offset and ordinal. Session runtime state retains positional progress and only the
current Turn/context/in-flight facts. Protocol input, request-control, tool, and media semantics
are checked against the resolved Protocol capabilities during selected materialization before
Trial execution, so unsupported fields cannot be silently discarded.

Focused artifact, feed, multimodal, identity/corruption, protocol-preflight, Selection, and
runtime-state tests pass (119 passed on 2026-08-19), including bounded RSS, stable positional
order, selected-only media, and cleanup after an atomic publication failure.
