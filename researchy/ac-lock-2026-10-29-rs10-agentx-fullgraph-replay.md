# AC LOCK — RS-10 AgentX full graph and continuous replay

Tip HARD: `b8825c850ca8a8cbedb569dd06d878216de4c72d` (master after #106; parent #107 RS-9 `00b8df98b9226353705a27b986b265bf50ce4094`).

Notion: https://app.notion.com/p/40891aaf20ca81d29017fc378fae1688

Wave-2 stamp: Eng order 4th, after RS-1, RS-3, and RS-9.

This file was not on that tip. It is recreated here so the lock path exists. It does not soften the HARD acceptance criteria below.

Product: AgentX full-graph honesty and continuous replay policy honesty. CLEAR means those two labels are honest, and Researchy CLEAR∥QA Mac can rerun this contract. CLEAR does not mean a short safe chain is a full graph, mismatched population tok/s are comparable, or a 43/43 Normalization claim.

Eng HOLD: do not squash until Researchy CLEAR∥QA Mac is dual-green, then pin the sha. This lock does not merge.

Kept published summary: 安全有限链通过；完整图峰值 149837/252709 超过 32768；持续 replay 双方采样/截止取消与 drain 不同.

## HARD AC

1. Tip and cites. Cite this lock, the Notion card, `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (row “AgentX 完整图与持续 replay”), `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `researchy/real-serving-open-issues-map-2026-10-28.md` RS-10, and the gather (`RESULTS.md`, `agentx_findings.md`, `agentx_vllm_findings.md`, `normalization_results.md`). Wave-2 Eng order 4th, after RS-1, RS-3, and RS-9. Do not redo RS-1, RS-3, or RS-9.
2. History stays. Do not rewrite the published 2026-10-28 tables. Do not invent that the full graph passed under 32768. Do not invent that continuous replay sampling, cutoff-cancel, and drain already match. Keep the short-chain success as a limited chain only. Keep “安全有限链通过；完整图峰值 149837/252709 超过 32768；持续 replay 双方采样/截止取消与 drain 不同”.
3. Full-graph honesty. When the peak context exceeds the model context (32768), label `unsupported_context`. That Soft-OK is not a pass and not a silent failure painted green. Point at the required larger context. Never upgrade a short or safe chain into “full graph OK”.
4. Continuous replay honesty. Document that sampling, cutoff-cancel, and drain differ. Same-policy replay is required before comparing continuous tok/s. Do not treat mismatched-policy tok/s as ranked comparable. When no same-policy run exists, the Soft-OK path is `policy_mismatch` / `not_yet_accepted`.
5. Soft-OK. `unsupported_context`, `policy_mismatch` / `not_yet_accepted`, offline / service down, and not-reproduced must not invent tok/s, a full-graph pass, or 43/43. A live port must not start a full AgentX fleet run.
6. Provenance. One limited-chain pass is not a fleet full-graph. RS-1, RS-3, or RS-9 being done does not close RS-10. Normalization 43/43 is out; do not claim it.
7. Scope is RS-10 only. No homepage, dig, #91, RS-2, RS-6, embedding/rerank, RS-11–RS-12, soft-core shrink, formula change, or ProtocolError loosen.
8. Soft core stays about 10963 and at most 11000. Prefer a core delta of 0. A head above 11000 fails this card.
9. CLEAR is `full_graph_and_replay`: full-graph honesty plus continuous replay policy honesty. It is not “short-chain=full-graph or 43/43”, and it is not a ranking of mismatched population tok/s. Researchy CLEAR∥QA Mac dual-green is outside this change; this repository records the contract those reviews can rerun.

## Soft-OK paths

- `unsupported_context`: archived full-graph peaks 149837 and 252709 exceed the published 32768 window. `required_context` points at a context that can carry those graphs. `full_graph_passed` stays false. The safe six-request chain and the root diagnostic stay limited-chain facts.
- `policy_mismatch` / `not_yet_accepted`: official sequential sampling versus with-replacement choice, official in-flight cancel versus stop-new-trees-then-drain. No comparable continuous tok/s. The published native tok/s rows stay unranked.
- Offline, or `:30000` down: no new run id, no tok/s, no full-graph pass, no 43/43, no AgentX fleet run.
- Not reproduced: `not_reproduced`. No invented tok/s.
- Port open: `live_contrast_not_executed`. Do not launch a full AgentX fleet to paint the card green.

## Out of scope

dig HOLD. Homepage. #91. RS-2. RS-6. Embedding/rerank. RS-11–RS-12. Do not redo RS-1, RS-3, or RS-9. Do not shrink soft core. Do not change a formula. Do not loosen ProtocolError. Do not claim 43/43.

## Where the contract is checked

- Observe-only labeler: `benchmarks/agentx_fullgraph_replay.py`
- Narrative a reviewer can read: `docs/research/agentx-fullgraph-replay-2026-10-29.md`
- Behavior tests: `tests/performance/test_agentx_fullgraph_replay.py`

The 2026-10-28 comparison tables, AgentX findings, and Normalization notes are inputs. This lock does not edit them.

```bash
uv run python benchmarks/agentx_fullgraph_replay.py
uv run pytest tests/performance/test_agentx_fullgraph_replay.py tests/core/test_code_size.py -q
uv lock --check
```

Report `clear` is `full_graph_and_replay`. `clear_means` is `full-graph honesty + continuous replay policy honesty`. `clear_does_not_mean` is `short-chain=full-graph or 43/43`. `full_graph.verdict` on the published peaks is `unsupported_context`. `replay.verdict` is `policy_mismatch`. `replay.same_policy_status` is `not_yet_accepted`. `full_graph_passed` is false. `claim_43_of_43` is false. `comparable_continuous_tok_s` is false.
