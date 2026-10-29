# 失败/取消人口与逐间隔 ITL：观察诚实

日期：2026-10-29。基线 tip `aa0f3921536e8834b426470cfd47f1604abaf594`（#109 RS-11 之后的 master；该提交的 git 父提交是 #108 `26cfc87866c68aaf0d750c4b033c8b7178be7448`）。Wave-2 Eng 顺序第 6 张，也是最后一张，在 RS-1、RS-3、RS-9、RS-10、RS-11 之后。

这张卡只回答两件事，外加一条已经发表的非缺陷说明。主比较是全成功时，失败/取消人口有没有被专门对照验收。逐间隔 ITL 的分位和标准差有没有持久化或重建。CLEAR 键是 `fail_cancel_and_itl`。`clear_means` 是 fail/cancel population honesty + per-interval ITL honesty。Researchy CLEAR∥QA Mac 可以按本仓库的契约重跑。`clear_does_not_mean` 是 `invent fail rate from all-success runs; invent ITL percentiles without persistence/rebuild; treat Event-ITL vs token-ITL mismatch as a product bug`。

锁与入口：

- 锁：`researchy/ac-lock-2026-10-29-rs12-fail-cancel-itl.md`
- Notion：https://app.notion.com/p/40891aaf20ca81b9b5c9cf629139ca29
- 对照表：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md`
- 汇总：`benchmarks/real_serving_validation_2026_10_28/RESULTS.md`
- 问题行：`researchy/real-serving-open-issues-map-2026-10-28.md`
- 当次采集：`RESULTS.md`、对照表未解决问题行，以及同目录里的 ITL / 失败边界：`sglang_seven_tool_results.md`、`vllm_seven_tool_results.md`、`natural_eos_control_results.md`、`failed_facts_audit.md`

公式、单位和分母不在这张卡里改。2026-10-28 的对照表不改。历史 usage 表和缓存表不改。ProtocolError 不放宽。

已发表摘要保持为：主比较全成功；ITL 独立核对事件数/望远镜均值，未重建未持久化逐间隔分位/标准差。还缺的是：有非零失败/取消人口的专门真实对照，以及逐间隔证据；不能补造为已验证。

## 主比较是全成功

对照表写明，正常完整组为每轮 16 成功、0 失败、0 取消。perf-benchmark 在两个引擎的原始矩阵中共 16 个独立组全部 16/16 成功。这些是已发表的组形状。`fail_rate` 与 `cancel_rate` 留空。全成功组没有非零失败或取消人口，不能据此验收非零分母语义。

| 已发表事实 | 值 | 是不是失败/取消人口验收 |
| --- | --- | --- |
| 主比较 | 全成功 | 否 |
| 完整组形状 | 16 成功、0 失败、0 取消 | 否，这不是已验证失败率 |
| 本工具原始矩阵 | 16 个独立组全部 16/16 成功 | 否 |
| 专门非零失败/取消对照 | 未执行 | 否 |

Soft-OK 文案是 `success_only_not_fail_cancel`。对照状态是 `fail_cancel_contrast_pending`。验收字段是 `not_yet_accepted`。`dedicated_contrast` 为 false。这不是把失败涂绿。

旁支案例留在各自的记录里，不升格为本卡对照：AISBench 一次停滞、GuideLLM 少收口、Normalization 的失败项、失败事实审计里的四个 Run。审计写明这四个 Run 没有非零取消或混合成功/失败，不能称这些路径已真实服务验收，也不虚构 HTTP 失败记录。

## 逐间隔 ITL 没有重建

SGLang 七工具写明：ITL 只独立验证事件间隔数量与望远镜均值；单个间隔未持久化，未把其分位或标准差补造为已验证。vLLM 七工具写明：未独立重建未持久化的逐 ITL 分位或标准差。自然 EOS 补充写明：ITL 仅独立校验事件数/望远镜均值，未重建不可用的逐间隔分位或标准差。失败事实审计的 Turn ITL mean 只核对首尾事件跨度除以事件间隔数，未恢复原始间隔、标准差或分位数。

Soft-OK 文案是 `itl_interval_not_persisted`。重建状态是 `itl_rebuild_pending`。`itl_p50`、`itl_p99`、`itl_stddev` 都为空。`per_interval_persisted` 与 `per_interval_rebuilt` 都为 false。调用方写上“已持久化”或“已重建”，而本标签器没有读到逐间隔证据时，理由是 `itl_evidence_not_observed`，数字不进入结果。

## 事件 ITL 与 token ITL

总报告保留原句：官方 token ITL 应对照本工具 TPOT；本工具事件 ITL 的分母是输出事件间隔数（N_events−1），token ITL/TPOT 的分母是 completion_tokens−1，多 token 合并输出时数值自然不同。本次没有发现这一差异构成本项目 bug。

Soft-OK 文案是 `event_vs_token_itl_non_bug`。`product_bug` 与 `fix_applied` 都为 false。把这个分母差异当成产品缺陷，或要求在这张卡里改掉它，理由是 `mismatch_is_not_a_product_bug`。标签器不修改公式。

## 还缺的对照

`required_contrast` 指向有非零失败/取消人口的专门真实对照，以及逐间隔证据。角色是 `required_not_measured`。`appointment_recorded`、`measured`、`executed` 都为 false。指出这个契约，不等于已经跑过，也不填写任何失败率或 ITL 分位。

调用方如果从全成功历史写上失败率或取消率，包括写成 0，理由是 `invented_fail_cancel_rate`，数字不进入结果。把全成功写成失败/取消人口已验收，理由是 `success_only_is_not_fail_cancel_done`。写上 ITL p50、p99 或标准差，理由是 `invented_itl`。

只打「已经测过专门对照」或「已经重建分位」的旗，而本标签器并没有执行那次对照或重建，理由分别是 `contrast_not_executed` 与 `itl_evidence_not_observed`。这张卡不靠调用方自报的数字变绿。

## 服务没开时不补数

- 不传服务地址，或 `:30000` 连不上：`offline`，Soft-OK。不写失败率，不写取消率，不写 ITL 分位或标准差，不启动失败/取消对照。
- 端口开着：`live_contrast_not_executed`。不自动开一轮失败/取消或 ITL 重建来把卡涂绿。
- 明确没有复现专门对照：`not_reproduced`。不补失败率，不补分位。逐间隔仍然是 `itl_interval_not_persisted`。

`.scratch/real-serving-2026-10-28/` 下的证据目录不被这张卡读取，也不补写里面的数值。历史 usage 表和缓存表不被改写。

## 不关闭、不重做

RS-1、RS-3、RS-9、RS-10、RS-11 完成，不关闭 RS-12。全成功主比较不是非零失败/取消人口验收。dig、homepage、#91、RS-2、RS-6、embedding/rerank 不在这张卡里。不重做 RS-1、RS-3、RS-9、RS-10、RS-11。公式不改。ProtocolError 不放宽。软核心保持 tip 上的约 10963，不超过 11000，核心增量优先为 0。本标签器位于 `benchmarks/`，不增加 `perf_benchmark` 行。

Eng 在 Researchy CLEAR∥QA Mac 双绿之前保持 HOLD，不 squash；双绿之后再钉 sha。本变更不代替那两次审查，也不合并。

## 复算

```bash
uv run python benchmarks/fail_cancel_itl.py
uv run pytest tests/performance/test_fail_cancel_itl.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `fail_cancel_and_itl`。`clear_means` 是 `fail/cancel population honesty + per-interval ITL honesty`。`clear_does_not_mean` 是 `invent fail rate from all-success runs; invent ITL percentiles without persistence/rebuild; treat Event-ITL vs token-ITL mismatch as a product bug`。`case.population.verdict` 是 `success_only_not_fail_cancel`。`fail_cancel_contrast_status` 是 `fail_cancel_contrast_pending`。`acceptance` 是 `not_yet_accepted`。`case.itl.verdict` 是 `itl_interval_not_persisted`。`itl_rebuild_status` 是 `itl_rebuild_pending`。`event_vs_token.verdict` 是 `event_vs_token_itl_non_bug`。`fail_rate`、`cancel_rate`、`itl_p50`、`itl_p99`、`itl_stddev` 都为 null。`product_bug` 为 false。
