# AC LOCK — W4-4 cache_salt + alternate prefix Formal dual-run

Tip SoT: `3912814131a924c42dda7c6b31564db170ee9b02` (after #118). Formal stamp tip remains `0f3df1030814ebb73d1fb91023fa666712b03531`. Wave-4 is OPEN (Joseph「盖章：全开」). dig HOLD. W4-1 and W4-2 stay parked. Codex #116 residual stays parked.

Notion W4-4: https://app.notion.com/p/40a91aaf20ca81ba9341d54fc60e3934

Bot: SWE.

This file was not on that tip. It is created here so the lock path exists. It does not soften the acceptance criteria below. CLEAR stays `cache_salt_prefix_dual_run`.

Product: Wave-4 Formal dual-run. Verify cache_salt avoidance and an alternate first_turn_prefix (or a documented other) scheme on the live Formal host, SGLang then vLLM, with new Wave-4 run ids. A reviewer can supply that capture, or the record is an honest Soft-OK with `formal_done` false. W4-3 (`obs_on_off_remeasure`) stays closed as a card and is not redone. LR-2 / #116 (`obs_on_off_overhead`) stays parked. RS-9 Soft-OK stays closed. The 2026-10-28 cache tables stay history. This lock is not a rewrite of any of them.

CLEAR=`cache_salt_prefix_dual_run`.

`clear_means` is `Formal dual-run verifying cache_salt avoidance AND an alternate first_turn_prefix (or documented other) scheme on the live Formal host — SGLang then vLLM — with honest Soft-OK when host/contrast unavailable and formal_done false`.

`clear_does_not_mean` is `Soft-OK blocked_on_host / no_host_requested alone closes Formal; inventing cache hit rates; treating Soft-OK as Formal Done`.

Soft-OK `blocked_on_host`, `no_host_requested`, and `live_contrast_not_executed` are honesty. They are not Formal CLEAR. `formal_done` stays false. `eng_allows_blocked_on_host_as_done` stays false. Soft-OK alone does not close Formal W4-4.

Eng HOLD: do not squash until Researchy CLEAR∥QA Mac is dual-green, then pin the sha. This lock does not merge.

## HARD AC

1. Tip baseline cites this lock, Notion W4-4, and the published cache history: `benchmarks/real_serving_validation_2026_10_28/cache_validation.py`, `cache_validation.md`, `cache_sglang_results.md`, `cache_vllm_results.md`. W4-3 / LR-2 / RS-9 stay pointers only: `researchy/ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md`, `benchmarks/observation_on_off_remeasure.py`, `researchy/ac-lock-2026-10-30-lr2-obs-overhead.md`, `researchy/ac-lock-2026-10-29-rs9-observation-dcp-overhead.md`. Tip pin is `3912814131a924c42dda7c6b31564db170ee9b02` after #118. Formal stamp tip is `0f3df1030814ebb73d1fb91023fa666712b03531`. The gap is a Formal SGLang-then-vLLM dual-run of cache_salt and an alternate prefix scheme with new Wave-4 run ids. The 2026-10-28 tables do not close it.
2. Do not rewrite history. Do not invent a cache hit rate. Do not treat null cached tokens, null overhead, or a missing metric as zero. Do not claim the hit rate is zero. An explicit observed integer 0 may be stored, and `zero_claim` stays false. Do not change a formula. Do not edit the 2026-10-28 cache tables or the W4-3 lock.
3. CLEAR=`cache_salt_prefix_dual_run` means the Formal dual-run contract. `clear_means` and `clear_does_not_mean` are the sentences above. A live capture uses new Wave-4 run ids (`run-w4-…`), SGLang image prefix `f832b5c39559`, then vLLM image repo `docker.xuanyuan.run/vllm/vllm-openai:latest` with a reviewer-supplied image id. This repository does not invent a vLLM image prefix. Soft-OK keeps `formal_done` false. Soft-OK alone does not close Formal W4-4. `live_remeasure_recorded` comes only from an explicit capture. `formal_done` stays false until dual-green outside this change.
4. Scope is W4-4 only. dig HOLD. No W4-1, W4-2, homepage, or dig. No Observation remeasure redo. No #116 Codex residual. Do not reopen W4-3, LR-2, or RS-9.
5. Soft core stays 10963 and at most 11000. Core delta versus this tip is 0. A head above 11000 fails this card. This harness lives under `benchmarks/`, `docs/research/`, `researchy/`, and `tests/performance/`.
6. Dual-green Researchy CLEAR∥QA Mac is outside this change. Eng HOLD squash until that dual-green, then pin the sha. This repository records the contract those reviews can rerun. This lock does not merge.

## Live host

- URL: `http://100.113.93.11:30000`
- Order: SGLang first, then vLLM. The probe does not switch engines.
- SGLang image repo: `docker.xuanyuan.run/lmsysorg/sglang:latest`
- SGLang image prefix: `f832b5c39559` (the prior prefix `06e4f2ed21af` is refused). Container historically `perf-validation-sglang`.
- vLLM image repo: `docker.xuanyuan.run/vllm/vllm-openai:latest`. No image prefix is configured here.
- Probe model: `Qwen3.5-4B`, `owned_by` `sglang` (the current Formal phase). A vLLM owner on the probe is `owned_by_mismatch`, not the dual-run.
- Probe: `GET /v1/models`, then `GET /metrics`. The probe does not start Observation and does not start a cache run.

When this environment does not request a host, the reason is `no_host_requested`. When the host is requested and unreachable, the reason is `host_unavailable`. Both outcomes are `blocked_on_host`, `formal_done` false, `cache_hit_rate` null, `overhead` null. When models and metrics are up and no capture is supplied, the outcome is `live_contrast_not_executed`. That is the live path while Formal is UP. It is still not Formal CLEAR.

## Soft-OK and capture gates

- No host address: `blocked_on_host` / `no_host_requested`. Hit rate and overhead stay null. Run ids stay empty. `formal_done` is false. `required_host` is `required_not_measured`.
- Host unreachable: `blocked_on_host` / `host_unavailable`. Same nulls. `formal_done` is false.
- Models HTTP is not 200: `service_down`. `formal_done` is false.
- Model id does not match: `model_mismatch`. Probe `owned_by` is not `sglang`: `owned_by_mismatch`. `formal_done` is false.
- `/metrics` is unreachable or not a non-empty HTTP 200: `metrics_unreachable` or `metrics_off`. `formal_done` is false.
- Models and metrics are up, and this invocation has no dual-run capture: `live_contrast_not_executed`. Hit rate and overhead stay null. `formal_done` is false. An open port does not start SGLang, vLLM, or Observation.
- `source` `published_cache`, `cache_sglang_results`, `cache_vllm_results`, or `2026-10-28`: `published_cache_is_not_wave4`.
- `source` `w4-3`, `obs_on_off_remeasure`, or `observation`: `observation_remeasure_is_not_cache_dual_run`.
- `source` `lr2`, `obs_on_off_overhead`, `#116`, or `codex_116`: `codex_116_is_not_w4_4`.
- `source` `rs9` or `rs9_soft_ok`: `rs9_soft_ok_is_not_w4_4`.
- `source` `estimate`: `estimate_is_not_measured`.
- `formal_done: true` on a capture: `formal_done_refused`. The flag stays false. The numbers are not adopted.
- A supplied `cache_hit_rate` / `hit_rate` that is not null: `invented_cache_hit_rate`. This harness does not record a hit rate.
- A supplied overhead of 0: `null_overhead_is_not_zero`. Any other overhead number: `overhead_is_not_this_card`.
- A `zero_claim` / `zero_cache_hit` / `zero_overhead` flag, or the words “cache hit rate is zero” / “overhead is zero”: `zero_claim_refused`. `zero_claim` stays false.
- Published 2026-10-28 run ids and image markers (`9c0bebd40abe`, `b5416a515191`, `06e4f2ed21af`) are refused. SGLang must carry `f832b5c39559`. vLLM must carry its repo and a non-published image id. A missing vLLM prefix is not filled in.
- Engines must be SGLang then vLLM. Each engine needs `cache_salt` (the historical mode name `salt` is the same scheme) and either `first_turn_prefix` or `other` with `documented_as`. The alternate must match across engines. Four distinct `run-w4-…` ids are required. `none` is not the alternate.
- Omitted cached tokens and `?` stay null. Non-integers are `cached_token_not_integer` and are not coerced to 0. An explicit 0 may be stored. `null_metrics_as_zero` stays false. `cache_hit_rate` stays null.
- A capture that passes the gates is `live_remeasure_recorded`. `acceptance` stays `not_yet_accepted`. `formal_done` stays false. `required_host.executed` stays false. `dual_run_executed` stays false. One capture does not close Formal W4-4 and does not rewrite the 2026-10-28 tables.

## Out of scope

dig HOLD. Homepage. W4-1. W4-2. Observation remeasure redo. Codex #116 residual. Do not reopen W4-3, LR-2, or RS-9. Do not shrink or grow soft core. Do not change a formula. Do not rewrite the 2026-10-28 cache tables. Do not claim the container image was inspected from this environment. Do not start Observation.

## Where the contract is checked

- Definitions and the live probe / capture harness: `benchmarks/cache_salt_prefix_dual_run.py`
- Narrative a reviewer can read: `docs/research/cache-salt-prefix-dual-run-2026-11-01.md`
- Behavior tests: `tests/performance/test_cache_salt_prefix_dual_run.py`
- Pointer row: `researchy/real-serving-open-issues-map-2026-10-28.md` section W4-4

W4-3 stays at `benchmarks/observation_on_off_remeasure.py` and `researchy/ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md`. LR-2 and RS-9 stay in their own files. This lock does not edit those files. The 2026-10-28 cache results are inputs. This lock does not edit them.

```bash
uv run python benchmarks/cache_salt_prefix_dual_run.py
uv run pytest tests/performance/test_cache_salt_prefix_dual_run.py tests/performance/test_observation_on_off_remeasure.py tests/core/test_code_size.py -q
uv lock --check
```

Report `clear` is `cache_salt_prefix_dual_run`. `clear_means` is `Formal dual-run verifying cache_salt avoidance AND an alternate first_turn_prefix (or documented other) scheme on the live Formal host — SGLang then vLLM — with honest Soft-OK when host/contrast unavailable and formal_done false`. `clear_does_not_mean` is `Soft-OK blocked_on_host / no_host_requested alone closes Formal; inventing cache hit rates; treating Soft-OK as Formal Done`. `acceptance` is `not_yet_accepted`. With no host address, `outcome` is `blocked_on_host` and `reason` is `no_host_requested`. When the host is unreachable, `reason` is `host_unavailable`. When the host answers models and metrics, `outcome` is `live_contrast_not_executed`. `formal_done` is false. `cache_hit_rate` is null. `overhead` is null. `zero_claim` is false. `null_metrics_as_zero` is false. `soft_ok_closes_formal` is false. `dual_run_executed` is false. `w4_3_redone` is false. `codex_116_redone` is false. `dig_hold` is true.
