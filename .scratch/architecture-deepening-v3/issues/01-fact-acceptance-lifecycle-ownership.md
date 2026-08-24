# 01 — Fact Acceptance lifecycle ownership

**What to build:** Make `PersistedFactIngestion` the single owner of Durable Fact Acceptance, including WAL durability, identity deduplication, bounded backpressure, worker lifecycle, close cancellation, reopen, and late-ingest behavior. Remove the standalone lifecycle gate module because it has no independent domain meaning or second adapter.

**Blocked by:** None — can start immediately.

**Status:** resolved

- [x] WAL acceptance and identity deduplication happen before queue publication.
- [x] Durable-acceptance callbacks run only after WAL acceptance.
- [x] Queue and WAL high-water remain bounded by configuration.
- [x] Close, cancellation, reopen, worker failure, and late ingest preserve current behavior.
- [x] Run and Trial lifecycle writes remain on the same public ingestion interface.
- [x] Lifecycle tests cross `PersistedFactIngestion` rather than the removed gate module.
- [x] No public SQLite adapter, compatibility facade, migration, or fallback is added.

## Answer

`PersistedFactIngestion` now owns its acceptance lifecycle through a private Durable Fact Acceptance
implementation. The standalone lifecycle gate and its private-seam test were removed. Public-seam
coverage proves a cancelled close commits accepted facts, permits restart, and accepts a subsequent
event without exposing worker or gate state.
