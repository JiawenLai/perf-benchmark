# AC LOCK — RS-3 one AISBench wait

Tip HARD: `da0e3f72b77d1f03179a37a02fe354baee0aa446` (master after #104 RS-1).

Notion: https://app.notion.com/p/40891aaf20ca810db042d8de489cd02e

Wave-2 stamp: Eng order 2nd.

This file was not on that tip. It is recreated here so the lock path exists. It does not soften the HARD acceptance criteria below.

Product: one documented stall. Wait-point honesty. A fleet incompatibility claim is out of bounds. CLEAR means the single case is labeled, or not-reproduced / offline is labeled. CLEAR does not mean AISBench is generally incompatible with SGLang or with serving.

## HARD AC

1. Tip baseline. Cite this lock, the Notion card, `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md`, `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `researchy/real-serving-open-issues-map-2026-10-28.md`, and the gather (`RESULTS.md`, `sglang_seven_tool_results.md`, `vllm_seven_tool_results.md`). The gap is the SGLang random C1 R1 AISBench case: 11 native successes, POST 12, RECV 11, cancel at about 660 seconds (659.75 s in the gather), and no final report. #104, #97, and #99–#103 are out of this change.
2. Do not rewrite history. Do not invent a stall cause and store it as fact. Keep POST 12, RECV 11, about 660 seconds, and no final report.
3. Honest wait-point path: the adapter subprocess timeout, the matrix process-group wait, and this observe-only labeler. The published stop is not proof that the default timer fired. The debug monitor exit is not the cause. Later completed groups are contrast only. Do not conclude that AISBench is generally incompatible with SGLang or serving.
4. Same-condition re-verify is Soft-OK. A new run id is required for a live attempt. If the stall is not recreated, the label is not-reproduced and the card does not fail for that reason. If `:30000` is down, offline Soft-OK. Do not invent a repro or a duration.
5. Provenance: one case is not a fleet. RS-2 and #97 are not this stall. RS-1 being done does not close this card.
6. Scope is RS-3 only. No homepage, dig, #91, RS-6, RS-2, embedding/rerank, #104, #97, #99–#103, RS-9–RS-12, soft-core shrink, formula change, or 43/43 claim.
7. Soft core stays about 10963 and at most 11000. Prefer a core delta of 0. A head above 11000 fails this card.
8. CLEAR is wait-point honesty, not a fleet ranking. Dual-green Researchy and QA Mac is outside this code change; this repository records the contract those reviews can rerun.

## Out of scope

dig HOLD. Homepage. #91. Wave-2 siblings other than this row. Do not reopen #104, #97, or #99–#103. Do not shrink soft core. Do not change a formula. Do not claim 43/43.

## Where the contract is checked

- Wait-point labeler, observe-only: `benchmarks/aisbench_stall_wait_point.py`
- Narrative a reviewer can read: `docs/research/aisbench-stall-wait-point-2026-10-29.md`
- Behavior tests: `tests/performance/test_aisbench_stall_wait_point.py`
- Harness bounds, unchanged defaults: `benchmarks/cross_tool_runners/evalscope-aisbench.md`

The 2026-10-28 comparison tables, the 659.75 s cancel, and the cache `?` tables are inputs. This lock does not edit them.
