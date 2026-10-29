# Real-serving open-issues map — RS-1 citation only

The full map was not on tip `66ad6fa01e5378553bfb7492b08beba7beebaa4d`. This file records only the RS-1 row those published results already state. Sibling rows are not copied and are not work on this card.

## RS-1 — cross-tool TTFT

Published seven-tool means, especially some vLLM bench C4 groups, show a lower TTFT while TPOT stays close. Those cells are separate runs. They do not record one request clock or one send→first-output predicate, so they cannot rank engines.

| Item | Published source |
| --- | --- |
| Gap statement | `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (section “TTFT 的差异比解码阶段明显”, and the open row “工具间 TTFT 差异”) |
| Run gather | `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `vllm_seven_tool_results.md`, `sglang_seven_tool_results.md` |
| Lock | `researchy/ac-lock-2026-10-29-rs1-ttft-cross-tool.md` |
| Notion | https://app.notion.com/p/40891aaf20ca8119a2d2defcf2010918 |

CLEAR for this row is provenance: label the clocks and the first-output predicate, or mark the pair non-comparable. It is not a claim that every TTFT gap has been removed. RS-5 and RS-8 being done does not close RS-1.

Not in this file: dig, homepage, #91, RS-2, RS-3, RS-4, RS-5, RS-6, RS-7, RS-8, RS-9, RS-10, RS-11, RS-12, embedding/rerank.
