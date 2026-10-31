# 失败/取消人口与逐间隔 ITL：活的对照

日期：2026-10-31。基线 tip `3e880173fd6b5fd6ed3ebafc3a288d85e5bfb068`（#116 LR-2 Observation 开/关开销 Soft-OK 合并之后的 master）。这是 LR-3 / W3-3，不是 Wave-2 的诚实标签复做。

RS-12（#110）已经交付 Soft-OK：主比较是全成功，逐间隔 ITL 的分位和标准差没有持久化、也没有重建，事件 ITL 与 token ITL 的分母差标成非缺陷。那张卡的 CLEAR 是 `fail_cancel_and_itl`。它不在活的服务主机上留下一次非零失败/取消人口，也不留下可以复查的逐间隔分位。所以 RS-12 Soft-OK 不关闭 LR-3。本注不改 `benchmarks/fail_cancel_itl.py`，不改 `docs/research/fail-cancel-itl-2026-10-29.md`，也不改 RS-12 锁。

CLEAR 键是 `fail_cancel_itl_live`。`clear_means` 是 `dedicated non-zero fail/cancel contrast evidence + per-interval ITL persistence/rebuild evidence a reviewer can run and inspect against the live host (new run id(s)), or an Eng-scoped Soft-OK path only when Eng explicitly allows`。`clear_does_not_mean` 是 `invent fail/cancel rates from all-success runs; invent ITL percentiles without persistence/rebuild; treat Event-ITL vs token-ITL mismatch as a product bug; redo of RS-12 Soft-OK; Soft-OK blocked_on_host alone closes Formal LR-3`。

这一踢不允许把 Soft-OK `blocked_on_host` 当成 Formal Done。`eng_allows_blocked_on_host_as_done` 为 false。`formal_done` 保持 false，直到 Researchy CLEAR∥QA Mac 对活证据双绿。Eng 在那之前 HOLD，不 squash。本锁不合并。

锁与入口：

- 锁：`researchy/ac-lock-2026-10-31-lr3-fail-cancel-itl.md`
- Notion：https://app.notion.com/p/40991aaf20ca81deb04ded8c493fcd10
- 对照表未解决行：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` 的「真实失败/取消统计与 ITL 细分核验」
- 汇总：`benchmarks/real_serving_validation_2026_10_28/RESULTS.md`
- 问题行：`researchy/real-serving-open-issues-map-2026-10-28.md` 的 RS-12
- 当次采集：`RESULTS.md`、对照表、`sglang_seven_tool_results.md`、`vllm_seven_tool_results.md`、`natural_eos_control_results.md`、`failed_facts_audit.md`
- 活主机默认地址：`http://100.113.93.11:30000`（`GET /v1/models`）。配置里的服务是 Windows Docker 容器 `perf-validation-sglang`，模型名 `Qwen3.5-4B`。连不上时不把这个配置写成已经测到的比率。

公式、单位和分母仍以 `docs/serving-benchmark-metrics.md` 为准。本文不改它们。2026-10-28 的表不改。已发表摘要仍是：主比较全成功；ITL 独立核对事件数/望远镜均值，未重建未持久化逐间隔分位/标准差。历史数字只留在原表里，不抄成新的失败率或分位。

## 缺口

对照表仍写着还缺：有非零失败/取消人口的专门真实对照，以及逐间隔证据；不能补造为已验证。RS-12 把这个缺口标成诚实的未验收。LR-3 要的是审查者能对着活主机跑、能查看的证据：非零失败/取消人口，以及持久化之后重建出来的逐间隔 ITL 分位和标准差，并带上新的 run id。事件 ITL 与 token ITL 的分母差继续是非缺陷，标签 `event_vs_token_itl_non_bug`。

## 契约

`benchmarks/fail_cancel_itl_live.py` 默认打到 `http://100.113.93.11:30000`。

- 先请求 `GET /v1/models`。连不上是 `blocked_on_host` / `host_unavailable`。HTTP 不是 200 是 `service_down`。`fail_rate`、`cancel_rate`、`itl_p50`、`itl_p99`、`itl_stddev`、`new_run_id` 留空。`required_live_contrast` 的角色是 `required_not_measured`。Soft-OK 不关闭 LR-3。
- 端口开着但这次不发送对照：`live_contrast_not_executed`。不把卡涂绿。
- 主机应答时，发送一次专门对照。成功请求是短的流式 Chat。取消请求在第一个输出事件之后由客户端断开，这是 `client_abort_after_first_output_event`，不是 2026-10-28 里的旁支停滞。失败请求使用专门的未知模型名，不是 embedding、Normalization 或失败事实审计里的那几个 Run。
- 比率的分母是这次对照里已经分出终态的请求：`succeeded + failed + cancelled`。失败加取消至少为 1 才写比率。全成功不写失败率 0。超时或没进终态的请求不进分母，也不算作失败。
- 只有成功请求的输出事件间隔进入 ITL。间隔是相邻输出事件接收时间之差，单位毫秒，分母是 `N_events−1`。空 content 且带 role 的帧不算输出事件。这些间隔以十进制字符串写在报告里。分位用 DuckDB `quantile_disc`，标准差用 `stddev_samp`，与指标插件同一对统计，不另造公式。不足两个间隔就不写分位和标准差。
- 取消请求上已经收到的事件不进入成功 ITL 池。
- `source` 为 `rs12_soft_ok` 时拒绝，理由是 `rs12_soft_ok_is_not_live`。
- 调用方写上 `product_bug` 或要求修好事件 ITL，理由是 `mismatch_is_not_a_product_bug`。`product_bug` 保持 false。
- 声明的比率或分位与计数、间隔重建不一致时拒绝，不采用那个声明。
- 一次记下来的对照出现在 `live` 下面。`acceptance` 仍是 `not_yet_accepted`。它不把 2026-10-28 那一行验收掉。`formal_done` 保持 false。

## 复算

```bash
uv run python benchmarks/fail_cancel_itl_live.py
uv run pytest tests/performance/test_fail_cancel_itl_live.py tests/performance/test_fail_cancel_itl.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `fail_cancel_itl_live`。`dig_hold` 为 true。`rs12_soft_ok_redone` 为 false。`formal_done` 为 false。`soft_ok_closes_lr3` 为 false。`product_bug` 为 false。`formula_changed` 为 false。主机不可达时 `outcome` 为 `blocked_on_host`，比率、分位和 `new_run_id` 为 null。那不是 Formal Done。

dig HOLD。不做 W3-4 到 W3-7，不重开 Wave-2，不重开 homepage、dig、#91，不做 Cobalt，不重测 Observation，不重做 RS-12、LR-1、LR-2。软核心保持 tip 上的约 10963，不超过 11000，核心增量优先为 0。本模块在 `benchmarks/`，不增加 `perf_benchmark` 行。
