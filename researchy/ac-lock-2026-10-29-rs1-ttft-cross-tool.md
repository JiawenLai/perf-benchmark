# AC LOCK — RS-1 TTFT cross-tool provenance

Tip HARD: `66ad6fa01e5378553bfb7492b08beba7beebaa4d` (master after #103 RS-8).

Notion: https://app.notion.com/p/40891aaf20ca8119a2d2defcf2010918

This file was not on that tip. It is recreated here so the lock path exists. It does not soften the HARD acceptance criteria below.

Product: measurement / causal isolation. Same-request clock plus a send→first-output segment comparison. Eliminating every cross-tool TTFT gap is not required. CLEAR means provenance, not an engine ranking and not “which engine is faster.”

## HARD AC

1. Tip baseline. Cite this lock, the Notion card, `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md`, `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `researchy/real-serving-open-issues-map-2026-10-28.md`, and the gather (`RESULTS.md`, `vllm_seven_tool_results.md`, `sglang_seven_tool_results.md`). The gap is a missing shared request clock and a missing first-output predicate. Some published vLLM bench C4 TTFT means are lower while TPOT stays close.
2. Do not rewrite history. Do not invent a TTFT. Do not treat an estimate as measured. Do not change a formula to paper over the gap.
3. Honest comparison path: a shared request clock, or the label non-comparable. Segment send→first-output. Keep each tool’s native definition distinct.
4. Same-condition re-verify is Soft-OK. A scoped C4 run is allowed only with a new run id. If `:30000` is down, offline Soft-OK. A residual TTFT delta is a Soft-OK warning when the labels are honest.
5. Provenance: a peer TTFT is not our Trial TTFT unless it is mapped. Close TPOT is not proof of the first-output event. RS-5 or RS-8 being done does not close this card.
6. Scope is RS-1 only. No dig, homepage, or first-wave reopen. No RS-3/9–12. No soft-core shrink.
7. Soft core stays about 10963 and at most 11000. Prefer a core delta of about 0.
8. CLEAR is provenance, not “the gaps are gone.” Dual-green Researchy and QA Mac is outside this code change; this repository records the provenance contract those reviews can rerun.

## Out of scope

dig HOLD. Wave-2 siblings. Do not reopen #99, #101, #102, or #103.

## Where the contract is checked

- Definitions and the published-mean labeler: `benchmarks/ttft_cross_tool_provenance.py`
- Narrative a reviewer can read: `docs/research/ttft-cross-tool-provenance-2026-10-29.md`
- Behavior tests: `tests/performance/test_ttft_cross_tool_provenance.py`

The 2026-10-28 comparison tables and cache `?` tables are inputs. This lock does not edit them.
