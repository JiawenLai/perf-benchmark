# AC LOCK — RS-11 high concurrency, long steady state, and tail latency

Tip HARD: `26cfc87866c68aaf0d750c4b033c8b7178be7448` (master after #108 RS-10). Git parent of that commit: `b8825c850ca8a8cbedb569dd06d878216de4c72d` (#106).

Notion: https://app.notion.com/p/40891aaf20ca817caea4cd2e84998147

Wave-2 stamp: Eng order 5th, after RS-1, RS-3, RS-9, and RS-10.

This file was not on that tip. It is recreated here so the lock path exists. It does not soften the HARD acceptance criteria below.

Product: scheduled same-condition acceptance honesty for high concurrency, long steady state, and tail latency. CLEAR means that label is honest, and Researchy CLEAR∥QA Mac can rerun this contract. CLEAR does not mean this C1/C4 × 16 × 2 batch is C1000, GPU saturation, or a stable p99, and it does not mean a p99 number or rank may be invented.

Eng HOLD: do not squash until Researchy CLEAR∥QA Mac is dual-green, then pin the sha. This lock does not merge.

Kept published summary: 本次仅 C1/C4、16 请求、两重复.

Still missing: 固定空闲压测机上的预定同条件验收；不把这批小样本当作 C1000、GPU 饱和或稳定 p99 结论.

## HARD AC

1. Tip and cites. Cite this lock, the Notion card, `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (row “高并发、长稳态、尾延迟”), `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `researchy/real-serving-open-issues-map-2026-10-28.md` RS-11, and the gather (`RESULTS.md`, the comparison open-issues file, `README.md`, `sglang_seven_tool_results.md`, `vllm_seven_tool_results.md`, `natural_eos_control_results.md`). Wave-2 Eng order 5th, after RS-1, RS-3, RS-9, and RS-10. Do not redo those cards.
2. History stays. Do not rewrite the published 2026-10-28 tables. Do not invent that C1000, GPU saturation, or a stable p99 already passed. Keep this batch labeled C1/C4 × 16 requests × 2 repeats only. Keep “本次仅 C1/C4、16 请求、两重复”.
3. Scheduled-acceptance honesty. When only the small sample exists, label Soft-OK `small_sample_not_fleet`, with `scheduled_acceptance_pending` and `not_yet_accepted`. That Soft-OK means the batch is not fleet C1000, not GPU 饱和, and not a stable p99. Point at the required scheduled same-condition acceptance on a fixed idle load machine. The pointer is not a measured run.
4. Do not extrapolate this sample into a C1000 or p99 ranking. Do not invent p99 numbers or ranks. A planned total of serial 16-request groups is not a concurrency figure and is not a tail sample.
5. Soft-OK offline, service down, and not-reproduced invent nothing. No fake p99. No fake C1000. No fake GPU-saturation pass.
6. Provenance. One C1/C4 batch is not fleet high-concurrency acceptance. RS-1, RS-3, RS-9, or RS-10 being done does not close RS-11.
7. Scope is RS-11 only. No homepage, dig, #91, RS-2, RS-6, embedding/rerank, RS-12, soft-core shrink, formula change, or ProtocolError loosen.
8. Soft core stays about 10963 and at most 11000. Prefer a core delta of 0. A head above 11000 fails this card.
9. CLEAR is `concurrency_steady_tail`: scheduled same-condition acceptance honesty. It is not “small-sample=C1000/p99 or invent rankings”. Researchy CLEAR∥QA Mac dual-green is outside this change; this repository records the contract those reviews can rerun.

## Soft-OK paths

- `small_sample_not_fleet` / `scheduled_acceptance_pending` / `not_yet_accepted`: the published shape is C1/C4 × 16 × 2. `c1000_passed`, `gpu_saturated`, and `stable_p99` stay false. `p99` stays empty. `required_acceptance` points at a scheduled same-condition acceptance on a fixed idle load machine and is `required_not_measured`.
- Offline, or `:30000` down: no new run id, no p99, no C1000 pass, no GPU-saturation pass, no fleet run.
- Not reproduced: `not_reproduced`. No invented p99 and no invented C1000.
- Port open: `live_contrast_not_executed`. Do not launch a high-concurrency fleet to paint the card green.

## Out of scope

dig HOLD. Homepage. #91. RS-2. RS-6. Embedding/rerank. RS-12. Do not redo RS-1, RS-3, RS-9, or RS-10. Do not shrink soft core. Do not change a formula. Do not loosen ProtocolError.

## Where the contract is checked

- Observe-only labeler: `benchmarks/concurrency_steady_tail.py`
- Narrative a reviewer can read: `docs/research/concurrency-steady-tail-2026-10-29.md`
- Behavior tests: `tests/performance/test_concurrency_steady_tail.py`

The 2026-10-28 comparison tables and the concurrency notes in that folder are inputs. This lock does not edit them.

```bash
uv run python benchmarks/concurrency_steady_tail.py
uv run pytest tests/performance/test_concurrency_steady_tail.py tests/core/test_code_size.py -q
uv lock --check
```

Report `clear` is `concurrency_steady_tail`. `clear_means` is `scheduled same-condition acceptance honesty`. `clear_does_not_mean` is `small-sample=C1000/p99 or invent rankings`. `batch.verdict` is `small_sample_not_fleet`. `batch.scheduled_acceptance_status` is `scheduled_acceptance_pending`. `batch.acceptance` is `not_yet_accepted`. `c1000_passed` is false. `gpu_saturated` is false. `stable_p99` is false. `p99` is null. `ranked` is false.
