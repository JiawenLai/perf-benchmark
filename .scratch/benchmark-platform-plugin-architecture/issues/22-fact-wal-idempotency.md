# 22 — 增加有界 WAL 和幂等 Fact ingestion

**What to build:** 核心结果 Facts 经过有界 WAL/FactStore 至少一次持久化、按 event ID 去重，并在压力下保持可见背压。

**Blocked by:** 08 — 实现独立 Run worker 生命周期; 20 — 实现 Go HTTP streaming Runtime Adapter

**Status:** resolved

- [x] Run/Trial/Logical Request/Attempt/Session 事实不会静默丢失。
- [x] 重试和重启按稳定 event ID 去重。
- [x] 队列达到上限时背压或让任务失败，不能无限增长。
- [x] durable acceptance 与在线事件发布顺序明确。
- [x] WAL 恢复测试能重建完整事实和 terminal completeness。

**Evidence:** `fact_event_ids` is a durable event identity ledger and `fact_wal` is a
bounded pending log in the canonical result database. `PersistedFactIngestion.ingest`
commits the WAL row before queue acceptance; `_write_batch` commits all fact families
and removes WAL rows in one transaction. `start()` replays pending rows after a worker
restart, duplicate event IDs are ignored, and `FactIngestionBackpressure` reports the
configured bound. Covered by `tests/test_fact_wal.py` and the existing ingestion tests.
