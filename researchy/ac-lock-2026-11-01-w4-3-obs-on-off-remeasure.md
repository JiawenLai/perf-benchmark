# AC LOCK — W4-3 live Observation on/off remeasure (metrics on)

Tip HARD: `8d511c8c5304fcc7543f3a3420bcb76a463c0aa6` (master after docs-only #113, which sits on #111, on the Formal stamp tip `0f3df1030814ebb73d1fb91023fa666712b03531` after #117 LR-3).

Notion W4-3: https://app.notion.com/p/40a91aaf20ca81e187d1e3569044bdbf

Bot: SWE.

This file was not on that tip. It is recreated here so the lock path exists. It does not soften the HARD acceptance criteria below. Prior tip cloud agents `bc-445916a3` and `bc-ab5fece6` were cancelled. This lock is the tip re-pin. CLEAR stays `obs_on_off_remeasure`.

Product: Wave-4 live residual. Same-condition Observation on/off remeasure with server metrics on, against Windows Docker xuanyuan `docker.xuanyuan.run/lmsysorg/sglang:latest` image prefix `f832b5c39559`, with new Wave-4 run ids. A reviewer can run and inspect the pair, or the record is an honest `blocked_on_host` with `formal_done` false. LR-2 #116 (`obs_on_off_overhead`) stays closed. RS-9 Soft-OK stays closed. This lock is not a redo of either.

CLEAR=`obs_on_off_remeasure`.

`clear_means` is `live same-condition Observation on/off remeasure with metrics on (new Wave-4 run ids), or honest blocked_on_host with formal_done false`.

`clear_does_not_mean` is `Soft-OK blocked_on_host closes Formal; overhead is zero; redo of LR-2 or RS-9; docs #111/#113 creep`.

Soft-OK `blocked_on_host` is honesty. It is not Formal CLEAR. `formal_done` stays false. `eng_allows_blocked_on_host_as_done` stays false.

Eng HOLD: do not squash until Researchy CLEAR∥QA Mac is dual-green, then pin the sha. This lock does not merge.

## HARD AC

1. Tip baseline cites this lock, Notion W4-3, and the prior Observation / LR-2 pointers: `researchy/ac-lock-2026-10-30-lr2-obs-overhead.md`, `benchmarks/observation_live_overhead.py`, `docs/research/observation-live-overhead-2026-10-30.md`, `researchy/ac-lock-2026-10-29-rs9-observation-dcp-overhead.md`, `docs/observation.md`, and `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (open row “Observation 深度与开销”). Tip pin is `8d511c8c5304fcc7543f3a3420bcb76a463c0aa6`. Formal stamp tip was `0f3df1030814ebb73d1fb91023fa666712b03531`. The tip moved by docs-only #111 and #113. The gap is a Wave-4 metrics-on remeasure with new run ids, beyond LR-2 and RS-9.
2. Do not rewrite history. Do not invent an overhead. Do not treat an estimate as measured. Do not claim zero overhead. Do not change a formula to paper over the gap. Do not edit the #111 or #113 doc sync.
3. CLEAR=`obs_on_off_remeasure` means the live metrics-on remeasure contract. `clear_means` and `clear_does_not_mean` are the sentences above. A live pair uses new Wave-4 run ids (`run-w4-…`), image prefix `f832b5c39559`, and metrics on. Soft-OK `blocked_on_host` keeps `formal_done` false. Soft-OK alone does not close Formal W4-3.
4. Scope is W4-3 only. dig HOLD. No W4-1, W4-2, or W4-4. No dig or homepage. No docs #111 or #113 creep. No redo of LR-2 #116 or RS-9 Soft-OK.
5. Soft core stays about 10963 and at most 11000. Prefer a core delta of 0. A head above 11000 fails this card. This harness lives under `benchmarks/`, `docs/research/`, `researchy/`, and `tests/performance/`.
6. Dual-green Researchy CLEAR∥QA Mac is outside this change. Eng HOLD squash until that dual-green, then pin the sha. This repository records the contract those reviews can rerun. This lock does not merge.

## Live host

- URL: `http://100.113.93.11:30000`
- Container: `perf-validation-sglang`
- Image repo: `docker.xuanyuan.run/lmsysorg/sglang:latest`
- Image prefix: `f832b5c39559` (the prior prefix `06e4f2ed21af` is refused)
- Model: `Qwen3.5-4B`, `owned_by` `sglang`
- Metrics: `GET /metrics` HTTP 200 with a non-empty body (`--enable-metrics`)
- Probe: `GET /v1/models`, then `GET /metrics`. The probe does not start an Observation run.

When this environment cannot reach the host, the report is Soft-OK `blocked_on_host`, `formal_done` false, `overhead` null. That is not Formal CLEAR.

## Soft-OK paths

- No host address, or the host is unreachable: `blocked_on_host` / `host_unavailable`. `overhead` stays empty. Run ids stay empty. `formal_done` is false. `required_host` is `required_not_measured`.
- Models HTTP is not 200: `service_down`. `formal_done` is false.
- Model id or `owned_by` does not match: `model_mismatch` or `owned_by_mismatch`. `formal_done` is false.
- `/metrics` is unreachable or not a non-empty HTTP 200: `metrics_unreachable` or `metrics_off`. `formal_done` is false.
- Models and metrics are up, and this invocation does not have a same-condition pair: `live_contrast_not_executed`. `overhead` stays empty. `formal_done` is false. An open port does not start an Observation run.
- `source` `estimate`: `estimate_is_not_measured`.
- `source` `published_link` or `link_up`: `link_up_is_not_overhead`.
- `source` `lr2` or `obs_on_off_overhead`: `lr2_is_not_wave4_remeasure`.
- `source` `rs9` or `rs9_soft_ok`: `rs9_soft_ok_is_not_wave4_remeasure`.
- `formal_done: true` on a capture: `formal_done_refused`. The flag stays false. The number is not adopted.
- A `zero_overhead` flag or the words “overhead is zero” are refused. A computed on-minus-off of `0` may be recorded, and `zero_overhead` stays false. `formal_done` stays false.
- Image prefix `06e4f2ed21af`: `prior_image_is_not_wave4`. A missing prefix `f832b5c39559`: `image_prefix_mismatch` or `image_id_required`.
- Run ids that are not new `run-w4-…` ids: `wave4_run_id_required`. Published link ids `run-2809493ebe78` and `run-c640b25b6c5d` are `published_run_is_not_live`.
- Metrics off on the capture or on either side: `metrics_off_is_not_remeasure`.
- A reviewer-supplied live pair that passes the gates is exposed as that pair’s on-minus-off number. `acceptance` stays `not_yet_accepted`. `formal_done` stays false. `required_host.executed` stays false. One pair does not accept the 2026-10-28 row and does not close Formal W4-3.

## Out of scope

dig HOLD. Homepage. W4-1. W4-2. W4-4. Docs #111. Docs #113. Do not redo LR-2 #116. Do not redo RS-9 Soft-OK. Do not shrink soft core. Do not change a formula. Do not rewrite the 2026-10-28 tables. Do not claim the container image was inspected from this environment.

## Where the contract is checked

- Definitions and the live probe / capture harness: `benchmarks/observation_on_off_remeasure.py`
- Narrative a reviewer can read: `docs/research/observation-on-off-remeasure-2026-11-01.md`
- Behavior tests: `tests/performance/test_observation_on_off_remeasure.py`
- Pointer row: `researchy/real-serving-open-issues-map-2026-10-28.md` section W4-3

LR-2 stays at `benchmarks/observation_live_overhead.py`, `docs/research/observation-live-overhead-2026-10-30.md`, and `researchy/ac-lock-2026-10-30-lr2-obs-overhead.md`. RS-9 stays at `benchmarks/observation_dcp_overhead.py`, `docs/research/observation-dcp-overhead-2026-10-29.md`, and `researchy/ac-lock-2026-10-29-rs9-observation-dcp-overhead.md`. This lock does not edit those files. `docs/observation.md` is a pointer only. This lock does not edit it. The 2026-10-28 comparison tables are inputs. This lock does not edit them.

```bash
uv run python benchmarks/observation_on_off_remeasure.py
uv run pytest tests/performance/test_observation_on_off_remeasure.py tests/performance/test_observation_live_overhead.py tests/performance/test_observation_dcp_overhead.py tests/core/test_code_size.py -q
uv lock --check
```

Report `clear` is `obs_on_off_remeasure`. `clear_means` is `live same-condition Observation on/off remeasure with metrics on (new Wave-4 run ids), or honest blocked_on_host with formal_done false`. `clear_does_not_mean` is `Soft-OK blocked_on_host closes Formal; overhead is zero; redo of LR-2 or RS-9; docs #111/#113 creep`. `acceptance` is `not_yet_accepted`. When the host is unreachable, `outcome` is `blocked_on_host`. `formal_done` is false. `overhead` is null. `zero_overhead` is false. `soft_ok_closes_formal` is false. `lr2_redone` is false. `rs9_soft_ok_redone` is false. `dig_hold` is true.
