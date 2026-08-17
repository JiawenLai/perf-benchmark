# 23 — 让 Online Projection 与 replay Projection 收敛

**What to build:** 在线 Projection 和最终 Projection 消费同一批 Persisted Run Facts，并在 Run 完成后得到一致结果。

**Blocked by:** 22 — 增加有界 WAL 和幂等 Fact ingestion

**Status:** ready-for-agent

- [x] Online Projection 只消费 durable acceptance 后的 Facts。
- [x] Projection 支持 init/apply/snapshot/finalize/replay 生命周期。
- [x] Run 完成后的 replay 结果与在线最终快照一致。
- [x] Projection formula identity 和 version 可审计。
- [x] Raw Facts 不被 Projection 修改，失败 Projection 不发布 partial result。

**Evidence:** `OnlineProjection` enforces durable acceptance, deduplicates event IDs,
freezes final snapshots, and replays through the same `OnlineMetricsReducer` and
`FORMULA_VERSION`. `PersistedFactIngestion.on_durable_acceptance` provides the
production ordering hook. Covered by `tests/test_online_projection.py`.
