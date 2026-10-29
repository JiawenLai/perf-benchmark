# AC LOCK — RS-12 fail/cancel population and per-interval ITL

Tip HARD: `aa0f3921536e8834b426470cfd47f1604abaf594` (master after #109 RS-11). Git parent of that commit: `26cfc87866c68aaf0d750c4b033c8b7178be7448` (#108).

Notion: https://app.notion.com/p/40891aaf20ca81b9b5c9cf629139ca29

Wave-2 stamp: Eng order 6th and last, after RS-1, RS-3, RS-9, RS-10, and RS-11.

This file was not on that tip. It is recreated here so the lock path exists. It does not soften the HARD acceptance criteria below.

Product: fail/cancel population honesty and per-interval ITL honesty. CLEAR means that label is honest, and Researchy CLEAR∥QA Mac can rerun this contract. CLEAR does not mean a fail rate may be invented from all-success runs, an ITL percentile may be invented without persistence or rebuild, or the Event-ITL vs token-ITL denominator mismatch is a product bug.

Eng HOLD: do not squash until Researchy CLEAR∥QA Mac is dual-green, then pin the sha. This lock does not merge.

Kept published summary: 主比较全成功；ITL 独立核对事件数/望远镜均值，未重建未持久化逐间隔分位/标准差.

Still missing: 有非零失败/取消人口的专门真实对照，以及逐间隔证据；不能补造为已验证.

## HARD AC

1. Tip and cites. Cite this lock, the Notion card, `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (row “真实失败/取消统计与 ITL 细分核验”), `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `researchy/real-serving-open-issues-map-2026-10-28.md` RS-12, and the gather (`RESULTS.md`, the comparison open-issues file, `sglang_seven_tool_results.md`, `vllm_seven_tool_results.md`, `natural_eos_control_results.md`, `failed_facts_audit.md`). Wave-2 Eng order 6th and last, after RS-1, RS-3, RS-9, RS-10, and RS-11. Do not redo those cards.
2. History stays. Do not rewrite the published 2026-10-28 tables, including historical usage and cache tables. Do not invent a fail rate or a cancel rate from the all-success main comparison. Keep “主比较全成功；ITL 独立核对事件数/望远镜均值，未重建未持久化逐间隔分位/标准差”.
3. Population honesty. When the main comparison is all-success, label Soft-OK `success_only_not_fail_cancel`, with `fail_cancel_contrast_pending` and `not_yet_accepted`. A complete group’s published shape is 16 successes, 0 failures, and 0 cancels. Those counts are not a verified fail rate. Point at a dedicated non-zero fail/cancel contrast. The pointer is not a measured run. The AISBench stall, GuideLLM short closes, normalization failures, and the four failed-facts runs are not that contrast.
4. Per-interval ITL honesty. When intervals were not persisted, label Soft-OK `itl_interval_not_persisted`, with `itl_rebuild_pending`. Checked facts stay the event-interval count and the telescope mean. `itl_p50`, `itl_p99`, and `itl_stddev` stay empty until persistence or a rebuild exists. A caller flag is not that evidence.
5. Event-ITL vs token-ITL stays a non-bug. Label Soft-OK `event_vs_token_itl_non_bug`. Event ITL’s denominator is `N_events−1`. Token ITL aligns with TPOT and uses `completion_tokens−1`. Do not “fix” that mismatch on this card.
6. Soft-OK offline, service down, and not-reproduced invent nothing. No fake fail rate. No fake cancel rate. No fake ITL percentile or stddev.
7. Provenance. RS-1, RS-3, RS-9, RS-10, or RS-11 being done does not close RS-12.
8. Scope is RS-12 only. No homepage, dig, #91, RS-2, RS-6, embedding/rerank, soft-core shrink, formula change, or ProtocolError loosen. Do not redo RS-1, RS-3, RS-9, RS-10, or RS-11.
9. Soft core stays about 10963 and at most 11000. Prefer a core delta of 0. A head above 11000 fails this card.
10. CLEAR is `fail_cancel_and_itl`: fail/cancel population honesty + per-interval ITL honesty. `clear_means` is `fail/cancel population honesty + per-interval ITL honesty`. `clear_does_not_mean` is `invent fail rate from all-success runs; invent ITL percentiles without persistence/rebuild; treat Event-ITL vs token-ITL mismatch as a product bug`. Researchy CLEAR∥QA Mac dual-green is outside this change; this repository records the contract those reviews can rerun.

## Soft-OK paths

- `success_only_not_fail_cancel` / `fail_cancel_contrast_pending` / `not_yet_accepted`: the main comparison is all-success. `fail_rate` and `cancel_rate` stay empty. `dedicated_contrast` stays false. `required_contrast` points at a dedicated non-zero fail/cancel population and is `required_not_measured`.
- `itl_interval_not_persisted` / `itl_rebuild_pending`: per-interval percentiles and stddev were not persisted and were not rebuilt. `itl_p50`, `itl_p99`, and `itl_stddev` stay empty.
- `event_vs_token_itl_non_bug`: the published denominator mismatch stays a non-bug. `product_bug` and `fix_applied` stay false.
- Offline, or `:30000` down: no new run id, no fail rate, no cancel rate, no ITL percentile, no ITL stddev.
- Not reproduced: `not_reproduced`. No invented rate and no invented percentile.
- Port open: `live_contrast_not_executed`. Do not launch a fail/cancel run or an ITL rebuild to paint the card green.

## Out of scope

dig HOLD. Homepage. #91. RS-2. RS-6. Embedding/rerank. Do not redo RS-1, RS-3, RS-9, RS-10, or RS-11. Do not shrink soft core. Do not change a formula. Do not loosen ProtocolError. Do not rewrite historical usage or cache tables.

## Where the contract is checked

- Observe-only labeler: `benchmarks/fail_cancel_itl.py`
- Narrative a reviewer can read: `docs/research/fail-cancel-itl-2026-10-29.md`
- Behavior tests: `tests/performance/test_fail_cancel_itl.py`

The 2026-10-28 comparison tables, the ITL notes in that folder, and the usage/cache tables are inputs or untouched history. This lock does not edit them.

```bash
uv run python benchmarks/fail_cancel_itl.py
uv run pytest tests/performance/test_fail_cancel_itl.py tests/core/test_code_size.py -q
uv lock --check
```

Report `clear` is `fail_cancel_and_itl`. `clear_means` is `fail/cancel population honesty + per-interval ITL honesty`. `clear_does_not_mean` is `invent fail rate from all-success runs; invent ITL percentiles without persistence/rebuild; treat Event-ITL vs token-ITL mismatch as a product bug`. `case.population.verdict` is `success_only_not_fail_cancel`. `case.population.fail_cancel_contrast_status` is `fail_cancel_contrast_pending`. `case.acceptance` is `not_yet_accepted`. `case.itl.verdict` is `itl_interval_not_persisted`. `case.itl.rebuild_status` is `itl_rebuild_pending`. `case.event_vs_token.verdict` is `event_vs_token_itl_non_bug`. `fail_rate` is null. `cancel_rate` is null. `itl_p50`, `itl_p99`, and `itl_stddev` are null. `product_bug` is false.
