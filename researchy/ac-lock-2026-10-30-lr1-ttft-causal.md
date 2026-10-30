# AC LOCK — LR-1 / W3-1 live TTFT causal evidence

Tip HARD: `04b636e9ca760876d954e43559edc5a907bc995e` (master after #110 RS-12; Wave-2 Soft-OK Done).

Notion LR-1: https://app.notion.com/p/40991aaf20ca81019f75d4ed5a3d1632

This file was not on that tip. It is recreated here so the lock path exists. It does not soften the HARD acceptance criteria below.

Product: live residual. Same-request clock plus send→first-output causal evidence a reviewer can run and inspect. RS-1 Soft-OK provenance stays closed. Provenance labels alone do not close this card.

CLEAR=`ttft_live_causal`.

Eng HOLD: do not squash until Researchy CLEAR∥QA Mac is dual-green, then pin the sha. This lock does not merge.

## HARD AC

1. Tip baseline cites this lock, Notion LR-1, `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (open row “工具间 TTFT 差异”, section “TTFT 的差异比解码阶段明显”), `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, the gather (`RESULTS.md`, `vllm_seven_tool_results.md`, `sglang_seven_tool_results.md`), and `researchy/real-serving-open-issues-map-2026-10-28.md`. The gap is live same-request clock and first-output causal evidence, beyond RS-1 Soft-OK labels.
2. Do not rewrite history. Do not invent a TTFT. Do not treat an estimate as measured. Do not change a formula to paper over the gap.
3. Same-request clock plus the send→first-output causal segment is the CLEAR path. Keep each tool’s native definition distinct.
4. CLEAR=`ttft_live_causal` means the live causal evidence contract. `clear_means` is `live same-request clock + send→first-output causal evidence`. `clear_does_not_mean` is `all cross-tool TTFT gaps gone; engine ranking; redo of RS-1 Soft-OK`. It is not “all cross-tool TTFT gaps gone”, not an engine ranking, and not a redo of RS-1 Soft-OK.
5. Scope is LR-1 / W3-1 only. dig HOLD. No LR-2. No LR-3. No W3-4, W3-5, W3-6, or W3-7. No Wave-2 reopen. No homepage, dig, or #91 reopen.
6. Soft core stays about 10963 and at most 11000. Prefer a core delta of 0. A head above 11000 fails this card.
7. Dual-green Researchy CLEAR∥QA Mac is outside this change. Eng HOLD squash until that dual-green, then pin the sha. This repository records the contract those reviews can rerun. This lock does not merge.

## Soft-OK paths

- No service address, or `:30000` down: `offline` / `not_yet_accepted`. `measured_ttft_ms` stays empty. `new_run_id` stays empty. `required_live_check` points at one live request on one shared monotonic clock and is `required_not_measured`.
- Port open: `live_check_not_executed`. Do not launch a load to paint the card green.
- `source` `estimate`: `estimate_is_not_measured`. No span is adopted.
- `source` `published_mean`: `published_mean_is_not_live_causal`. The 2026-10-28 cells stay history.
- `source` `provenance`: `rs1_provenance_is_not_live_causal`. RS-1 Soft-OK does not close LR-1.
- A reviewer-supplied live capture with integer-nanosecond `send` and `first_output` on one `request_id` and one `clock_id` is exposed as that capture’s segment. Gather acceptance stays `not_yet_accepted` until the serving-host check is actually executed. One capture does not close every cross-tool gap and does not rank engines.
- Different tool-native predicates stay unmapped. No residual is subtracted from them.

## Out of scope

dig HOLD. Homepage. #91. LR-2. LR-3. W3-4 through W3-7. Do not redo RS-1 Soft-OK. Do not reopen Wave-2. Do not shrink soft core. Do not change a formula. Do not rewrite the 2026-10-28 tables.

## Where the contract is checked

- Definitions and the live capture harness: `benchmarks/ttft_live_causal.py`
- Narrative a reviewer can read: `docs/research/ttft-live-causal-2026-10-30.md`
- Behavior tests: `tests/performance/test_ttft_live_causal.py`

RS-1 stays at `benchmarks/ttft_cross_tool_provenance.py`, `docs/research/ttft-cross-tool-provenance-2026-10-29.md`, and `researchy/ac-lock-2026-10-29-rs1-ttft-cross-tool.md`. This lock does not edit those files. The 2026-10-28 comparison tables are inputs. This lock does not edit them.

```bash
uv run python benchmarks/ttft_live_causal.py
uv run pytest tests/performance/test_ttft_live_causal.py tests/performance/test_ttft_cross_tool_provenance.py tests/core/test_code_size.py -q
uv lock --check
```

Report `clear` is `ttft_live_causal`. `clear_means` is `live same-request clock + send→first-output causal evidence`. `clear_does_not_mean` is `all cross-tool TTFT gaps gone; engine ranking; redo of RS-1 Soft-OK`. `acceptance` is `not_yet_accepted`. `measured_ttft_ms` is null. `rs1_soft_ok_redone` is false. `engine_ranking` is false. `formula_changed` is false. `gaps_closed` is false. `dig_hold` is true.
