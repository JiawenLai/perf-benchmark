# Real-serving open-issues map — RS-1, RS-3, RS-9, RS-10, RS-11, and RS-12, plus LR-1 and LR-2

The full map was not on tip `66ad6fa01e5378553bfb7492b08beba7beebaa4d`. RS-1 was recorded from that tip. RS-3 is recorded against tip `da0e3f72b77d1f03179a37a02fe354baee0aa446`. RS-9 is recorded against tip `df982c9e1b1400d7c39b7e5b19f18f6a0a635c74`. RS-10 is recorded against tip `b8825c850ca8a8cbedb569dd06d878216de4c72d`. RS-11 is recorded against tip `26cfc87866c68aaf0d750c4b033c8b7178be7448`. RS-12 is recorded against tip `aa0f3921536e8834b426470cfd47f1604abaf594`. Sibling rows are not copied and are not work on these cards. LR-1 / W3-1 is recorded against tip `04b636e9ca760876d954e43559edc5a907bc995e`. That row points at live causal evidence. It does not reopen the Wave-2 rows above as undone. LR-2 / W3-2 is recorded against tip `9c42871c99cf1050087ef9ed73ff84684ad323ae`. That row points at `obs_on_off_overhead`: a same-condition Observation on/off overhead number or honest blocked_on_host. It does not reopen RS-9 Soft-OK. W4-3 is recorded against tip `8d511c8c5304fcc7543f3a3420bcb76a463c0aa6`. That row points at `obs_on_off_remeasure`: a live same-condition Observation on/off remeasure with metrics on and new Wave-4 run ids, or honest blocked_on_host with formal_done false. It does not reopen LR-2 / #116 or RS-9 Soft-OK. Formal stamp tip `0f3df1030814ebb73d1fb91023fa666712b03531` moved by docs-only #111 and #113. W4-4 is recorded against tip `3912814131a924c42dda7c6b31564db170ee9b02` (after #118). That row points at `cache_salt_prefix_dual_run`: a Formal dual-run of cache_salt avoidance and an alternate first_turn_prefix (or documented other) scheme on the live Formal host, SGLang then vLLM, or honest Soft-OK with formal_done false. It does not reopen W4-3, LR-2 / #116, or RS-9 Soft-OK. It does not rewrite the 2026-10-28 cache tables. W4-1 is recorded against tip `cf546068dbeaa6587674fd0472e17a6f8b5c81d2` (after #119). That row points at `competitor_random_shared`: a Formal remasure of competitor tools versus perf-benchmark on random generation and a shared-supported dataset, SGLang then vLLM, with new `run-w4-` hex run ids, or honest Soft-OK with `formal_done` false. It does not reopen W4-2, W4-3, or W4-4, and it does not reuse the 2026-10-28 seven-tool MATRIX as Formal proof. W4-2 is recorded against tip `c081f5e8483b1ff0ac3fd79adb42d08d701e3e5d` (after #120). That row points at `each_normalization_live`: a Formal remasure of each in-scope normalization plugin on the live Formal host, SGLang then vLLM, with new `run-w4-` hex run ids and per-plugin honesty labels, or honest Soft-OK with `formal_done` false. It does not reopen W4-1, W4-3, or W4-4, it does not unlock dig, and it does not reuse the 2026-10-28 normalization tables or a 43/43 claim as Formal proof.

## RS-1 — cross-tool TTFT

Published seven-tool means, especially some vLLM bench C4 groups, show a lower TTFT while TPOT stays close. Those cells are separate runs. They do not record one request clock or one send→first-output predicate, so they cannot rank engines.

| Item | Published source |
| --- | --- |
| Gap statement | `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (section “TTFT 的差异比解码阶段明显”, and the open row “工具间 TTFT 差异”) |
| Run gather | `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `vllm_seven_tool_results.md`, `sglang_seven_tool_results.md` |
| Lock | `researchy/ac-lock-2026-10-29-rs1-ttft-cross-tool.md` |
| Notion | https://app.notion.com/p/40891aaf20ca8119a2d2defcf2010918 |

CLEAR for this row is provenance: label the clocks and the first-output predicate, or mark the pair non-comparable. It is not a claim that every TTFT gap has been removed. RS-5 and RS-8 being done does not close RS-1. Live same-request clock and send→first-output causal evidence is LR-1 / W3-1 (`ttft_live_causal`). This row stays RS-1 Soft-OK provenance and is not reopened.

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

## RS-9 — Observation depth / DCP profiling / overhead contrast

Both engines had a real monitoring link for about 45 seconds on one Windows WDDM/WSL2 host. WSL DCGM basic GPU three fields passed. DCP profiling is unsupported on that environment. Observation on/off same-condition performance contrast is not accepted. Link-up is not DCP support and is not zero overhead. One environment is not a fleet. The kept published summary is: WSL DCGM 三字段 OK；DCP profiling 不支持；监控开/关同条件未验收.

| Item | Published source |
| --- | --- |
| Gap statement | `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (section “仍未解决或尚未验收”, row “Observation 深度与开销”) |
| Run gather | `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `sglang_observation_cache_findings.md`, `observation.md` |
| Lock | `researchy/ac-lock-2026-10-29-rs9-observation-dcp-overhead.md` |
| Notion | https://app.notion.com/p/40891aaf20ca81209a0ac75fed8d4550 |
| Epic | https://app.notion.com/p/40891aaf20ca819a9cbff4c1afdb0550 |
| Wave-2 | Eng order 3rd, after #104 RS-1 and #105 RS-3 |

CLEAR for this row is DCP capability honesty plus Observation on/off overhead honesty. The documented WSL host is Soft-OK as `unsupported on WSL`, with a pointer at a required profiling-capable host and no DCP samples or durations. RS-1 and RS-3 being done does not close RS-9. Alloy metric rename stays out.

## RS-10 — AgentX full graph and continuous replay

The safe limited chain passed on one 32,768-context service. Archived full-graph peaks are 149837 and 252709, both above 32768, so the full graph is `unsupported_context`. That is not a pass. Continuous replay sampling, cutoff-cancel, and drain differ between the official harness and this tool, so the published tok/s populations are not ranked. A short-chain success is limited-chain only. Normalization 43/43 is out. The kept published summary is: 安全有限链通过；完整图峰值 149837/252709 超过 32768；持续 replay 双方采样/截止取消与 drain 不同.

| Item | Published source |
| --- | --- |
| Gap statement | `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (section “仍未解决或尚未验收”, row “AgentX 完整图与持续 replay”) |
| Run gather | `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `agentx_findings.md`, `agentx_vllm_findings.md`, `normalization_results.md` |
| Lock | `researchy/ac-lock-2026-10-29-rs10-agentx-fullgraph-replay.md` |
| Notion | https://app.notion.com/p/40891aaf20ca81d29017fc378fae1688 |
| Wave-2 | Eng order 4th, after RS-1, RS-3, and RS-9 |

CLEAR for this row is full-graph honesty plus continuous replay policy honesty (`full_graph_and_replay`). The published peaks are Soft-OK as `unsupported_context`, with a pointer at a larger context and no invented full-graph pass. Continuous replay is Soft-OK as `policy_mismatch` / `not_yet_accepted` until a same-policy run exists. Mismatched-policy tok/s are not ranked. RS-1, RS-3, and RS-9 being done does not close RS-10. Normalization 43/43 stays out.

## RS-11 — high concurrency, long steady state, and tail latency

The published 2026-10-28 matrix is C1/C4 only, 16 requests per group, and two repeats. C1/C4 means concurrency caps 1 and 4. That batch is not a C1000 run, not GPU saturation, and not a stable p99. A scheduled same-condition acceptance on a fixed idle load machine is still required. One C1/C4 batch is not fleet high-concurrency acceptance. The kept published summary is: 本次仅 C1/C4、16 请求、两重复. Still missing: 固定空闲压测机上的预定同条件验收；不把这批小样本当作 C1000、GPU 饱和或稳定 p99 结论.

| Item | Published source |
| --- | --- |
| Gap statement | `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (section “仍未解决或尚未验收”, row “高并发、长稳态、尾延迟”) |
| Run gather | `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `README.md`, `sglang_seven_tool_results.md`, `vllm_seven_tool_results.md`, `natural_eos_control_results.md` |
| Lock | `researchy/ac-lock-2026-10-29-rs11-concurrency-steady-tail.md` |
| Notion | https://app.notion.com/p/40891aaf20ca817caea4cd2e84998147 |
| Wave-2 | Eng order 5th, after RS-1, RS-3, RS-9, and RS-10 |

CLEAR for this row is scheduled same-condition acceptance honesty (`concurrency_steady_tail`). `clear_means` is `scheduled same-condition acceptance honesty`. `clear_does_not_mean` is `small-sample=C1000/p99 or invent rankings`. When only this small sample exists, Soft-OK is `small_sample_not_fleet` / `scheduled_acceptance_pending` / `not_yet_accepted`, with a pointer at the required acceptance and no invented p99, rank, C1000 pass, or GPU-saturation pass. RS-1, RS-3, RS-9, and RS-10 being done does not close RS-11.

## RS-12 — fail/cancel population and per-interval ITL

The published main comparison is all-success. A complete group in that comparison is 16 successes, 0 failures, and 0 cancels in the round. Those counts are the published group shape. They are not a verified fail rate or cancel rate, and they do not accept non-zero fail/cancel population semantics. ITL in that gather was checked as an event-interval count and a telescope mean. Per-interval percentiles and stddev were not persisted and were not rebuilt. A dedicated non-zero fail/cancel contrast is still required, together with per-interval evidence. Incidental cases (the one AISBench stall, GuideLLM short closes, normalization failures, and the four failed-facts runs) are not that contrast. Event ITL uses denominator `N_events−1`. Token ITL aligns with TPOT and uses denominator `completion_tokens−1`. Multi-token chunks make those numbers differ. That mismatch is a published non-bug. The kept published summary is: 主比较全成功；ITL 独立核对事件数/望远镜均值，未重建未持久化逐间隔分位/标准差. Still missing: 有非零失败/取消人口的专门真实对照，以及逐间隔证据；不能补造为已验证.

| Item | Published source |
| --- | --- |
| Gap statement | `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (section “仍未解决或尚未验收”, row “真实失败/取消统计与 ITL 细分核验”) |
| Run gather | `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `sglang_seven_tool_results.md`, `vllm_seven_tool_results.md`, `natural_eos_control_results.md`, `failed_facts_audit.md` |
| Lock | `researchy/ac-lock-2026-10-29-rs12-fail-cancel-itl.md` |
| Notion | https://app.notion.com/p/40891aaf20ca81b9b5c9cf629139ca29 |
| Wave-2 | Eng order 6th and last, after RS-1, RS-3, RS-9, RS-10, and RS-11 |

CLEAR for this row is fail/cancel population honesty plus per-interval ITL honesty (`fail_cancel_and_itl`). `clear_means` is `fail/cancel population honesty + per-interval ITL honesty`. `clear_does_not_mean` is `invent fail rate from all-success runs; invent ITL percentiles without persistence/rebuild; treat Event-ITL vs token-ITL mismatch as a product bug`. When the main comparison is all-success, Soft-OK is `success_only_not_fail_cancel` / `fail_cancel_contrast_pending` / `not_yet_accepted`, with no invented fail rate or cancel rate. When per-interval ITL was not persisted, Soft-OK is `itl_interval_not_persisted` / `itl_rebuild_pending`, with no invented p50, p99, or stddev. The event-versus-token denominator mismatch is Soft-OK `event_vs_token_itl_non_bug`. RS-1, RS-3, RS-9, RS-10, and RS-11 being done does not close RS-12.

Not in this file: dig, homepage, #91, RS-2, RS-4, RS-5, RS-6, RS-7, RS-8, embedding/rerank.

## LR-1 / W3-1 — live same-request TTFT causal evidence

RS-1 Soft-OK provenance stays closed. It labels published means as non-comparable. It does not record a live same-request clock or a send→first-output causal segment, so it does not close LR-1. The open row is still 「工具间 TTFT 差异」: vLLM bench is lower on some C4 groups while TPOT stays close, and the missing piece is still 同一请求时钟及发送/首输出语义的逐段对照. This card does not invent a TTFT and does not rewrite that table.

| Item | Published source |
| --- | --- |
| Gap statement | `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (open row “工具间 TTFT 差异”) |
| Run gather | `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `vllm_seven_tool_results.md`, `sglang_seven_tool_results.md` |
| Lock | `researchy/ac-lock-2026-10-30-lr1-ttft-causal.md` |
| Notion | https://app.notion.com/p/40991aaf20ca81019f75d4ed5a3d1632 |
| Tip | `04b636e9ca760876d954e43559edc5a907bc995e` |
| Wave-3 | W3-1 only. dig HOLD. No LR-2, LR-3, or W3-4 through W3-7 |

CLEAR for this row is the live causal evidence contract (`ttft_live_causal`). `clear_means` is `live same-request clock + send→first-output causal evidence`. `clear_does_not_mean` is `all cross-tool TTFT gaps gone; engine ranking; redo of RS-1 Soft-OK`. When the serving host is offline, Soft-OK is `offline` / `not_yet_accepted`, with a pointer at the required live check and no invented TTFT. An open port does not start a run. Wave-2 rows above stay recorded and are not reopened as undone.

## LR-2 / W3-2 — live Observation on/off overhead

RS-9 Soft-OK stays closed and is not reopened. It labels DCP as unsupported on the documented WSL host and labels the published on/off contrast as not yet accepted. It does not record a live same-condition Observation on/off overhead number, so it does not close LR-2. The open row is still 「Observation 深度与开销」: both engines had a 45-second monitoring link, WSL DCGM basic three fields passed, DCP profiling is unsupported, and 监控开/关同条件性能对照尚未验收. This card does not invent an overhead and does not rewrite that table.

| Item | Published source |
| --- | --- |
| Gap statement | `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (open row “Observation 深度与开销”) |
| Run gather | `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `sglang_observation_cache_findings.md`, `observation.md` |
| Lock | `researchy/ac-lock-2026-10-30-lr2-obs-overhead.md` |
| Notion | https://app.notion.com/p/40991aaf20ca8155ad4ceccb17758ebc |
| Tip | `9c42871c99cf1050087ef9ed73ff84684ad323ae` |
| Wave-3 | W3-2 only. dig HOLD. No LR-3, or W3-4 through W3-7. No Cobalt, #114, or #115 |

CLEAR for this row is the live on/off overhead contract (`obs_on_off_overhead`). `clear_means` is `same-condition Observation on/off overhead number or honest blocked_on_host`. `clear_does_not_mean` is `overhead is zero; DCP works on WSL; redo of RS-9 Soft-OK`. When this host cannot run the contrast, Soft-OK is `blocked_on_host` / `not_yet_accepted`, with a pointer at the required host and no invented overhead. An open port does not start a run. Wave-2 rows above stay recorded and are not reopened as undone. RS-9 Soft-OK stays closed and is not reopened.

## LR-3 / W3-3 — live fail/cancel population and per-interval ITL

RS-12 Soft-OK stays closed and is not reopened. It labels the published main comparison as all-success and labels per-interval ITL percentiles as not persisted. It does not record a live non-zero fail/cancel population or a rebuilt per-interval ITL, so it does not close LR-3. The open row is still 「真实失败/取消统计与 ITL 细分核验」. This card does not invent a fail rate, a cancel rate, or an ITL percentile, and it does not rewrite that table. Event-ITL versus token-ITL stays `event_vs_token_itl_non_bug`.

| Item | Published source |
| --- | --- |
| Gap statement | `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (open row “真实失败/取消统计与 ITL 细分核验”) |
| Run gather | `benchmarks/real_serving_validation_2026_10_28/RESULTS.md`, `sglang_seven_tool_results.md`, `vllm_seven_tool_results.md`, `natural_eos_control_results.md`, `failed_facts_audit.md` |
| Lock | `researchy/ac-lock-2026-10-31-lr3-fail-cancel-itl.md` |
| Notion | https://app.notion.com/p/40991aaf20ca81deb04ded8c493fcd10 |
| Tip | `3e880173fd6b5fd6ed3ebafc3a288d85e5bfb068` |
| Live host | `http://100.113.93.11:30000` |
| Wave-3 | W3-3 only. dig HOLD. No W3-4 through W3-7. No Cobalt. Observation re-measure PARK |

CLEAR for this row is the live residual contract (`fail_cancel_itl_live`). `clear_means` is `dedicated non-zero fail/cancel contrast evidence + per-interval ITL persistence/rebuild evidence a reviewer can run and inspect against the live host (new run id(s)), or an Eng-scoped Soft-OK path only when Eng explicitly allows`. `clear_does_not_mean` is `invent fail/cancel rates from all-success runs; invent ITL percentiles without persistence/rebuild; treat Event-ITL vs token-ITL mismatch as a product bug; redo of RS-12 Soft-OK; Soft-OK blocked_on_host alone closes Formal LR-3`. This kick does not allow Soft-OK `blocked_on_host` as Done. When the host is unreachable, rates and ITL stay empty and `required_live_contrast` stays `required_not_measured`. Wave-2 rows above stay recorded and are not reopened as undone. RS-12 Soft-OK stays closed and is not reopened.

## W4-3 — live Observation on/off remeasure with metrics on

LR-2 / #116 stays closed and is not reopened. RS-9 Soft-OK stays closed and is not reopened. Those rows label an earlier on/off contract and DCP honesty. They do not record a Wave-4 metrics-on remeasure with new `run-w4-` run ids on image prefix `f832b5c39559`, so they do not close W4-3. The open row is still 「Observation 深度与开销」. This card does not invent an overhead and does not rewrite that table. Formal stamp tip `0f3df1030814ebb73d1fb91023fa666712b03531` moved by docs-only #111 and #113. Tip pin is `8d511c8c5304fcc7543f3a3420bcb76a463c0aa6`.

| Item | Published source |
| --- | --- |
| Gap statement | `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` (open row “Observation 深度与开销”) |
| Prior Observation / LR-2 | `researchy/ac-lock-2026-10-30-lr2-obs-overhead.md`, `benchmarks/observation_live_overhead.py`, `docs/research/observation-live-overhead-2026-10-30.md`, `docs/observation.md` |
| Lock | `researchy/ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md` |
| Notion | https://app.notion.com/p/40a91aaf20ca81e187d1e3569044bdbf |
| Tip | `8d511c8c5304fcc7543f3a3420bcb76a463c0aa6` |
| Formal stamp tip | `0f3df1030814ebb73d1fb91023fa666712b03531` |
| Live host | `http://100.113.93.11:30000` |
| Image | `docker.xuanyuan.run/lmsysorg/sglang:latest` prefix `f832b5c39559` |
| Wave-4 | W4-3 only. dig HOLD. No W4-1, W4-2, or W4-4. No #111/#113 docs creep |

CLEAR for this row is the live metrics-on remeasure contract (`obs_on_off_remeasure`). `clear_means` is `live same-condition Observation on/off remeasure with metrics on (new Wave-4 run ids), or honest blocked_on_host with formal_done false`. `clear_does_not_mean` is `Soft-OK blocked_on_host closes Formal; overhead is zero; redo of LR-2 or RS-9; docs #111/#113 creep`. When this host cannot run the contrast, Soft-OK is `blocked_on_host` / `not_yet_accepted`, with `formal_done` false and no invented overhead. An open `/metrics` port does not start a run. LR-2 and RS-9 stay closed and are not reopened. Soft-OK does not close Formal W4-3.

## W4-4 — cache_salt and alternate prefix on SGLang, then vLLM

W4-3 stays recorded and is not reopened. LR-2 / #116 stays parked and is not reopened. RS-9 Soft-OK stays closed and is not reopened. The 2026-10-28 cache tables stay history. They are not a Wave-4 dual-run on image prefix `f832b5c39559` with new `run-w4-` run ids, SGLang then vLLM, so they do not close W4-4. This card does not invent a cache hit rate and does not rewrite those tables. Tip pin is `3912814131a924c42dda7c6b31564db170ee9b02` after #118. Formal stamp tip is `0f3df1030814ebb73d1fb91023fa666712b03531`. Wave-4 is OPEN. dig HOLD.

| Item | Published source |
| --- | --- |
| History | `benchmarks/real_serving_validation_2026_10_28/cache_sglang_results.md`, `cache_vllm_results.md`, `cache_validation.py` |
| Lock | `researchy/ac-lock-2026-11-01-w4-4-cache-salt-prefix.md` |
| Narrative | `docs/research/cache-salt-prefix-dual-run-2026-11-01.md` |
| Notion | https://app.notion.com/p/40a91aaf20ca81ba9341d54fc60e3934 |
| Tip | `3912814131a924c42dda7c6b31564db170ee9b02` |
| Formal stamp tip | `0f3df1030814ebb73d1fb91023fa666712b03531` |
| Live host | `http://100.113.93.11:30000` |
| SGLang | `docker.xuanyuan.run/lmsysorg/sglang:latest` prefix `f832b5c39559`, container `perf-validation-sglang` |
| vLLM | `docker.xuanyuan.run/vllm/vllm-openai:latest`; no image prefix is configured |
| Wave-4 | W4-4 only. dig HOLD. No W4-1, W4-2, Observation remeasure redo, or #116 |

CLEAR for this row is the Formal dual-run contract (`cache_salt_prefix_dual_run`). `clear_means` is `Formal dual-run verifying cache_salt avoidance AND an alternate first_turn_prefix (or documented other) scheme on the live Formal host — SGLang then vLLM — with honest Soft-OK when host/contrast unavailable and formal_done false`. `clear_does_not_mean` is `Soft-OK blocked_on_host / no_host_requested alone closes Formal; inventing cache hit rates; treating Soft-OK as Formal Done`. No host address is `no_host_requested`. An unreachable host is `host_unavailable`. Models and metrics up, without a capture, is `live_contrast_not_executed`. Those three are Soft-OK. `formal_done` stays false. `cache_hit_rate` and `overhead` stay null, which is not a zero claim. A probe does not start Observation and does not switch the host to vLLM. `live_remeasure_recorded` comes only from an explicit capture and still does not close Formal W4-4. W4-3, LR-2 / #116, and RS-9 stay as they are.

## W4-1 — competitor compare on random and shared datasets, SGLang then vLLM

W4-4 stays recorded and is not reopened. W4-3 stays recorded and is not reopened. W4-2 stays parked until Eng names it. The 2026-10-28 seven-tool MATRIX stays history. Those tables are not a Wave-4 remasure with new `run-w4-` hex run ids on random generation and a shared-supported dataset, SGLang then vLLM, so Soft-OK MATRIX does not close W4-1. This card does not invent a pass rate and does not rewrite those tables. Tip pin is `cf546068dbeaa6587674fd0472e17a6f8b5c81d2` after #119. Parent tip is `3912814131a924c42dda7c6b31564db170ee9b02`. Formal stamp tip is `0f3df1030814ebb73d1fb91023fa666712b03531`. Wave-4 is OPEN. dig HOLD.

| Item | Published source |
| --- | --- |
| History | `benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md`, `RESULTS.md`, `sglang_seven_tool_results.md`, `vllm_seven_tool_results.md` |
| Lock | `researchy/ac-lock-2026-11-01-w4-1-competitor-random-shared.md` |
| Narrative | `docs/research/competitor-random-shared-2026-11-01.md` |
| Evidence | `qa/w4-1-competitor-random-shared/` |
| Notion | https://app.notion.com/p/40a91aaf20ca81aebeb0de5f06d46a59 |
| Epic | https://app.notion.com/p/40a91aaf20ca817ba41ce41ba6e5d6db |
| Tip | `cf546068dbeaa6587674fd0472e17a6f8b5c81d2` |
| Formal stamp tip | `0f3df1030814ebb73d1fb91023fa666712b03531` |
| Live host | `http://100.113.93.11:30000` |
| SGLang | `docker.xuanyuan.run/lmsysorg/sglang:latest` prefix `f832b5c39559`, container `perf-validation-sglang` |
| vLLM | `docker.xuanyuan.run/vllm/vllm-openai:latest`; no image prefix is configured |
| Wave-4 | W4-1 only. dig HOLD. No W4-2, W4-3 redo, W4-4 redo, or Codex residual |

CLEAR for this row is the Formal competitor remasure contract (`competitor_random_shared`). `clear_means` is `measured competitor compare remasure (random + shared datasets) with new run ids (host UP preferred); Soft-OK blocked_on_host is honesty only unless Eng accepts Formal Soft-OK`. `clear_does_not_mean` is `Soft-OK MATRIX alone; invent pass rates; rewrite 2026-10-28 tables; Soft-OK blocked_on_host / no_host_requested alone while Eng prefers live; W4-2/W4-3/W4-4 redo`. No host address is `no_host_requested`, which is not `host_unavailable` and is not Formal Soft-OK. An unreachable host is `host_unavailable` and cites the probe time, target, and probe result. Models and metrics up, without a capture, is `live_contrast_not_executed`. A remasure that was attempted and did not reproduce is `not_reproduced`. Those paths are Soft-OK honesty. `formal_done` stays false. `pass_rate` stays null, which is not a zero and not a pass. A probe does not start competitor tools and does not switch the host to vLLM. `live_remeasure_recorded` comes only from an explicit capture with new `run-w4-` plus 12 lowercase hex run ids and still does not close Formal W4-1. Soft-OK MATRIX was not reused as Formal proof. W4-2, W4-3, and W4-4 stay as they are.

## W4-2 — each normalization plugin on the live host, SGLang then vLLM

W4-1 stays recorded and is not reopened. W4-3 stays recorded and is not reopened. W4-4 stays recorded and is not reopened. The 2026-10-28 normalization tables stay history. Those tables, and a stitched 43/43 reading of them, are not a Wave-4 remasure with new `run-w4-` hex run ids for each in-scope normalization plugin, SGLang then vLLM, so Soft-OK normalization history does not close W4-2. This card does not invent a pass rate and does not rewrite those tables. Tip pin is `c081f5e8483b1ff0ac3fd79adb42d08d701e3e5d` after #120. Parent tip is `cf546068dbeaa6587674fd0472e17a6f8b5c81d2`. Formal stamp tip is `0f3df1030814ebb73d1fb91023fa666712b03531`. Wave-4 is OPEN. dig HOLD. This is the last Wave-4 Formal card.

| Item | Published source |
| --- | --- |
| History | `benchmarks/real_serving_validation_2026_10_28/normalization_results.md`, `comparison_tables_and_open_issues.md`, `RESULTS.md` |
| Matrix adapter | `benchmarks/real_serving_validation_2026_10_28/normalization_matrix.py` paired by `benchmarks/each_normalization_live.py` |
| Lock | `researchy/ac-lock-2026-11-01-w4-2-each-normalization-live.md` |
| Narrative | `docs/research/each-normalization-live-2026-11-01.md` |
| Evidence | `qa/w4-2-each-normalization-live/` |
| Notion | https://app.notion.com/p/40a91aaf20ca8149acd4d1851888f654 |
| Epic | https://app.notion.com/p/40a91aaf20ca817ba41ce41ba6e5d6db |
| Tip | `c081f5e8483b1ff0ac3fd79adb42d08d701e3e5d` |
| Formal stamp tip | `0f3df1030814ebb73d1fb91023fa666712b03531` |
| Live host | `http://100.113.93.11:30000` |
| SGLang | `docker.xuanyuan.run/lmsysorg/sglang:latest` prefix `f832b5c39559`, container `perf-validation-sglang` |
| vLLM | `docker.xuanyuan.run/vllm/vllm-openai:latest`; no image prefix is configured |
| Wave-4 | W4-2 only. dig HOLD. No W4-1 redo, W4-3 redo, W4-4 redo, or Codex residual |

CLEAR for this row is the Formal each-normalization remasure contract (`each_normalization_live`). `clear_means` is `measured each-normalization live remasure with new run ids (host UP preferred); Soft-OK blocked_on_host is honesty only unless Eng accepts Formal Soft-OK`. `clear_does_not_mean` is `Soft-OK MATRIX / Soft-OK normalization tables alone; invent pass rates; rewrite 2026-10-28 tables; claim 43/43; Soft-OK blocked_on_host / no_host_requested alone while Eng prefers live; dig unlock; W4-1/W4-3/W4-4 redo`. No host address is `no_host_requested`, which is not `host_unavailable` and is not Formal Soft-OK. An unreachable host is `host_unavailable` and cites the probe time, target, and probe result. A model endpoint that is not HTTP 200 is `service_down`. Models and metrics up, without a capture, is `live_contrast_not_executed`. A remasure that was attempted and did not reproduce is `not_reproduced`. Those paths are Soft-OK honesty. `formal_done` stays false. `pass_rate` stays null, which is not a zero and not a pass. `claimed_43_of_43` stays false. A probe does not start `normalization_matrix.py` and does not switch the host to vLLM. `live_remeasure_recorded` comes only from an explicit capture with new `run-w4-` plus 12 lowercase hex run ids and an honesty label on each in-scope plugin (`passed`, `fail`, `template_limit`, `context_exceed`, `unsupported`, `indeterminate`). Those labels stay labeled. They do not close Formal W4-2. Soft-OK normalization tables were not reused as Formal proof. W4-1, W4-3, and W4-4 stay as they are. dig stays HOLD.
