# Real-serving open-issues map — RS-1 and RS-3

The full map was not on tip `66ad6fa01e5378553bfb7492b08beba7beebaa4d`. RS-1 was recorded from that tip. RS-3 is recorded against tip `da0e3f72b77d1f03179a37a02fe354baee0aa446`. Sibling rows are not copied and are not work on either card.

## RS-1 — cross-tool TTFT

Published seven-tool means, especially some vLLM bench C4 groups, show a lower TTFT while TPOT stays close. Those cells are separate runs. They do not record one request clock or one send→first-output predicate, so they cannot rank engines.

| Item | Published source |
| --- | --- |
| Gap statement | `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (section “TTFT 的差异比解码阶段明显”, and the open row “工具间 TTFT 差异”) |
| Run gather | `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `vllm_seven_tool_results.md`, `sglang_seven_tool_results.md` |
| Lock | `researchy/ac-lock-2026-10-29-rs1-ttft-cross-tool.md` |
| Notion | https://app.notion.com/p/40891aaf20ca8119a2d2defcf2010918 |

CLEAR for this row is provenance: label the clocks and the first-output predicate, or mark the pair non-comparable. It is not a claim that every TTFT gap has been removed. RS-5 and RS-8 being done does not close RS-1.

## RS-3 — one AISBench wait

One SGLang random C1 R1 AISBench run stopped without a final report. The published facts are 11 native successes, POST 12, RECV 11, cancel at 659.75 s (also written 约 660 秒), and no final report. The client wait after decode is unlocalized. This is one case. It is not a claim that AISBench is generally incompatible with SGLang or with serving. Later completed groups are contrast only.

| Item | Published source |
| --- | --- |
| Gap statement | `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (section 5, and the open row “AISBench 一次停滞”) |
| Run gather | `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `sglang_seven_tool_results.md`, `vllm_seven_tool_results.md` |
| Lock | `researchy/ac-lock-2026-10-29-rs3-aisbench-stall.md` |
| Notion | https://app.notion.com/p/40891aaf20ca810db042d8de489cd02e |
| Wave-2 | Eng order 2nd, after #104 RS-1 |

CLEAR for this row is a single-case wait-point label, or an honest not-reproduced / offline Soft-OK. It is not a fleet ranking. RS-1 being done does not close RS-3. RS-2 and #97 are not this stall.

Not in this file: dig, homepage, #91, RS-2, RS-4, RS-5, RS-6, RS-7, RS-8, RS-9, RS-10, RS-11, RS-12, embedding/rerank.
