# AC LOCK — LR-3 / W3-3 live fail/cancel population and per-interval ITL

Tip HARD: `3e880173fd6b5fd6ed3ebafc3a288d85e5bfb068` (master after #116 LR-2 Obs on/off overhead Soft-OK merge).

Notion LR-3: https://app.notion.com/p/40991aaf20ca81deb04ded8c493fcd10

This file was not on that tip. It is recreated here so the lock path exists. It does not soften the HARD acceptance criteria below.

Product: live residual. Dedicated non-zero fail/cancel population contrast on a live serving host, and persisted or rebuilt per-interval ITL percentiles and stddev, that a reviewer can run and inspect. RS-12 Soft-OK stays closed. Honesty labels alone do not close this card. This lock is not a redo of RS-12 Soft-OK.

CLEAR=`fail_cancel_itl_live`.

`clear_means` is `dedicated non-zero fail/cancel contrast evidence + per-interval ITL persistence/rebuild evidence a reviewer can run and inspect against the live host (new run id(s)), or an Eng-scoped Soft-OK path only when Eng explicitly allows`.

`clear_does_not_mean` is `invent fail/cancel rates from all-success runs; invent ITL percentiles without persistence/rebuild; treat Event-ITL vs token-ITL mismatch as a product bug; redo of RS-12 Soft-OK; Soft-OK blocked_on_host alone closes Formal LR-3`.

This kick does not allow Soft-OK `blocked_on_host` as Done. `eng_allows_blocked_on_host_as_done` stays false.

Eng HOLD: do not squash until Researchy CLEAR∥QA Mac is dual-green on the live evidence, then pin the sha. This lock does not merge.

## HARD AC

1. Tip baseline cites this lock, Notion LR-3, `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (open row “真实失败/取消统计与 ITL 细分核验”), `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, the gather (`RESULTS.md`, the comparison open-issues file, `sglang_seven_tool_results.md`, `vllm_seven_tool_results.md`, `natural_eos_control_results.md`, `failed_facts_audit.md`), and `researchy/real-serving-open-issues-map-2026-10-28.md` RS-12. RS-12 Soft-OK docs are prior honesty only. The gap is live fail/cancel plus live per-interval ITL, beyond RS-12 Soft-OK. Do not redo RS-12 / #110, LR-1 / #112, or LR-2 / #116.
2. Do not rewrite history. Do not invent a fail rate or a cancel rate. Do not invent an ITL percentile or stddev. Do not change a formula to paper over the gap.
3. CLEAR=`fail_cancel_itl_live` means the live residual contract. Measurable live evidence is the preferred path. `clear_means` and `clear_does_not_mean` are the sentences above. It is not a redo of RS-12 Soft-OK, and Soft-OK `blocked_on_host` alone does not close Formal LR-3.
4. Scope is LR-3 / W3-3 only. dig HOLD. No dig Formal. No W3-4, W3-5, W3-6, or W3-7. No Wave-2 reopen. No homepage, dig, or #91 reopen. No Cobalt or UI. Do not redo RS-12 Soft-OK. Observation re-measure stays PARK.
5. Soft core stays about 10963 and at most 11000. Prefer a core delta of 0. A head above 11000 fails this card.
6. Dual-green Researchy CLEAR∥QA Mac is outside this change. Eng HOLD squash until that dual-green on the live evidence, then pin the sha. This repository records the contract those reviews can rerun. This lock does not merge.

## Soft-OK paths

These labels are honesty only. They do not close Formal LR-3 on this kick.

- The live host is unreachable: `blocked_on_host` / `host_unavailable` / `service_down`. `fail_rate`, `cancel_rate`, `itl_p50`, `itl_p99`, `itl_stddev`, and `new_run_id` stay empty. `required_live_contrast` points at a dedicated non-zero fail/cancel population plus per-interval ITL and is `required_not_measured`. State that Soft-OK does not close LR-3.
- Port open, and this invocation does not send the contrast: `live_contrast_not_executed`. Rates and ITL stay empty.
- `source` `rs12_soft_ok`: `rs12_soft_ok_is_not_live`. RS-12 Soft-OK does not close LR-3.
- Per-interval percentiles were not persisted and were not rebuilt: `itl_interval_not_persisted`. `itl_p50`, `itl_p99`, and `itl_stddev` stay empty.
- The dedicated population was not observed: `fail_cancel_contrast_pending`. Rates stay empty. An all-success run does not become a verified fail rate of 0.
- The contrast was not reproduced: `not_reproduced`. No invented rate and no invented percentile.
- Event-ITL versus token-ITL stays `event_vs_token_itl_non_bug`. Do not “fix” that mismatch on this card.
- A reviewer-supplied or harness-run live contrast with a non-zero fail/cancel population, a new run id, and persisted event intervals whose DuckDB `quantile_disc` / `stddev_samp` rebuild matches the reported percentiles is exposed as that attempt. The 2026-10-28 row stays `not_yet_accepted`. One attempt does not accept that row. `formal_done` stays false until Researchy CLEAR∥QA Mac dual-green.

## Out of scope

dig HOLD. Homepage. #91. W3-4 through W3-7. Cobalt. Observation re-measure. Do not redo RS-12 Soft-OK. Do not reopen Wave-2. Do not redo LR-1 or LR-2. Do not shrink soft core. Do not change a formula. Do not treat Event-ITL as a bug. Do not rewrite the 2026-10-28 tables.

## Where the contract is checked

- Definitions and the live capture harness: `benchmarks/fail_cancel_itl_live.py`
- Narrative a reviewer can read: `docs/research/fail-cancel-itl-live-2026-10-31.md`
- Behavior tests: `tests/performance/test_fail_cancel_itl_live.py`

RS-12 stays at `benchmarks/fail_cancel_itl.py`, `docs/research/fail-cancel-itl-2026-10-29.md`, and `researchy/ac-lock-2026-10-29-rs12-fail-cancel-itl.md`. This lock does not edit those files. The 2026-10-28 comparison tables are inputs. This lock does not edit them.

The live harness defaults to `http://100.113.93.11:30000` and attempts `GET /v1/models`, then a dedicated contrast when that host answers. Client abort after the first output event is the cancel cohort. A dedicated unknown-model request is the fail cohort. Succeeded requests’ output-event intervals are persisted on the report and rebuilt with DuckDB `quantile_disc` and `stddev_samp`. That is event ITL (`N_events−1`), not token ITL.

```bash
uv run python benchmarks/fail_cancel_itl_live.py
uv run pytest tests/performance/test_fail_cancel_itl_live.py tests/performance/test_fail_cancel_itl.py tests/core/test_code_size.py -q
uv lock --check
```

Report `clear` is `fail_cancel_itl_live`. `dig_hold` is true. `rs12_soft_ok_redone` is false. `formal_done` is false. `soft_ok_closes_lr3` is false. `blocked_on_host_closes_formal` is false. `product_bug` is false. `formula_changed` is false. When the host is unreachable, `outcome` is `blocked_on_host`, and `fail_rate`, `cancel_rate`, `itl_p50`, `itl_p99`, `itl_stddev`, and `new_run_id` are null.
