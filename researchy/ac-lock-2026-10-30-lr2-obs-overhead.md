# AC LOCK — LR-2 / W3-2 live Observation on/off overhead

Tip HARD: `9c42871c99cf1050087ef9ed73ff84684ad323ae` (master after #115 Unify responsive Cobalt workbench and D3 task workflows).

Notion LR-2: https://app.notion.com/p/40991aaf20ca8155ad4ceccb17758ebc

This file was not on that tip. It is recreated here so the lock path exists. It does not soften the HARD acceptance criteria below.

Product: live residual. Same-condition Observation on/off overhead number a reviewer can run and inspect, or an honest `blocked_on_host`. RS-9 Soft-OK stays closed. DCP and overhead honesty labels alone do not close this card. This lock is not a redo of RS-9 Soft-OK.

CLEAR=`obs_on_off_overhead`.

Eng HOLD: do not squash until Researchy CLEAR∥QA Mac is dual-green, then pin the sha. This lock does not merge.

## HARD AC

1. Tip baseline cites this lock, Notion LR-2, `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (open row “Observation 深度与开销”), `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, the gather (`RESULTS.md`, `sglang_observation_cache_findings.md`, `observation.md`, and the seven-tool observation-off matrix), and `researchy/real-serving-open-issues-map-2026-10-28.md` RS-9. The gap is live same-condition on/off overhead, beyond RS-9 Soft-OK.
2. Do not rewrite history. Do not invent an overhead. Do not treat an estimate as measured. Do not change a formula to paper over the gap.
3. CLEAR=`obs_on_off_overhead` means the live on/off overhead contract. `clear_means` is `same-condition Observation on/off overhead number or honest blocked_on_host`. `clear_does_not_mean` is `overhead is zero; DCP works on WSL; redo of RS-9 Soft-OK`. It is not “overhead is zero”, not “DCP works on WSL”, and not a redo of RS-9 Soft-OK.
4. Scope is LR-2 / W3-2 only. dig HOLD. No LR-3. No W3-4, W3-5, W3-6, or W3-7. No Wave-2 reopen. No homepage, dig, or #91 reopen. No Cobalt, #114, or #115 product work.
5. Soft core stays about 10963 and at most 11000. Prefer a core delta of 0. A head above 11000 fails this card.
6. Dual-green Researchy CLEAR∥QA Mac is outside this change. Eng HOLD squash until that dual-green, then pin the sha. This repository records the contract those reviews can rerun. This lock does not merge.

## Soft-OK paths

- No host address, or the host is down: `blocked_on_host` / `not_yet_accepted`. `overhead` stays empty. `new_run_id` stays empty. `required_host` points at one same-condition on/off contrast and is `required_not_measured`.
- Port open: `live_contrast_not_executed`. The label stays `blocked_on_host`. Do not launch an Observation run to paint the card green.
- `source` `estimate`: `estimate_is_not_measured`. No number is adopted.
- `source` `published_link`, or `link_up`: `link_up_is_not_overhead`. The 45-second link checks stay history.
- `source` `rs9_soft_ok`: `rs9_soft_ok_is_not_live_overhead`. RS-9 Soft-OK does not close LR-2.
- A `zero_overhead` flag or the words “overhead is zero” are refused. A computed on-minus-off of `0` may be recorded, and `zero_overhead` stays false.
- `dcp_supported` or `profiling_passed` is `dcp_claim_refused`. `dcp_works_on_wsl` stays false. Link-up is not a DCP pass.
- A reviewer-supplied live pair with integer-or-decimal side values, distinct new run ids, and server collection actually toggled is exposed as that pair’s on-minus-off number. Gather acceptance stays `not_yet_accepted` until the host check is actually executed. One pair does not accept the 2026-10-28 row.
- Stopping Alloy while server collection stays on is `alloy_stop_is_not_server_off`. Published run ids `run-2809493ebe78` and `run-c640b25b6c5d` are not this contrast.

## Out of scope

dig HOLD. Homepage. #91. LR-3. W3-4 through W3-7. Cobalt. #114. #115. Do not redo RS-9 Soft-OK. Do not reopen Wave-2. Do not shrink soft core. Do not change a formula. Do not rewrite the 2026-10-28 tables.

## Where the contract is checked

- Definitions and the live capture harness: `benchmarks/observation_live_overhead.py`
- Narrative a reviewer can read: `docs/research/observation-live-overhead-2026-10-30.md`
- Behavior tests: `tests/performance/test_observation_live_overhead.py`

RS-9 stays at `benchmarks/observation_dcp_overhead.py`, `docs/research/observation-dcp-overhead-2026-10-29.md`, and `researchy/ac-lock-2026-10-29-rs9-observation-dcp-overhead.md`. This lock does not edit those files. The 2026-10-28 comparison tables are inputs. This lock does not edit them.

```bash
uv run python benchmarks/observation_live_overhead.py
uv run pytest tests/performance/test_observation_live_overhead.py tests/performance/test_observation_dcp_overhead.py tests/core/test_code_size.py -q
uv lock --check
```

Report `clear` is `obs_on_off_overhead`. `clear_means` is `same-condition Observation on/off overhead number or honest blocked_on_host`. `clear_does_not_mean` is `overhead is zero; DCP works on WSL; redo of RS-9 Soft-OK`. `acceptance` is `not_yet_accepted`. `outcome` is `blocked_on_host`. `overhead` is null. `zero_overhead` is false. `dcp_works_on_wsl` is false. `rs9_soft_ok_redone` is false. `dig_hold` is true.
