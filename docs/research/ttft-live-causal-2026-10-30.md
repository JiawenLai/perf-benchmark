# 同请求时钟与 send→first-output：活的因果证据

日期：2026-10-30。基线 tip `04b636e9ca760876d954e43559edc5a907bc995e`（#110 RS-12 之后的 master）。这是 LR-1 / W3-1，不是 Wave-2 的诚实标签复做。

RS-1（#104）已经交付 Soft-OK provenance：已发表的工具间 TTFT 均值在映射之前标成 `non_comparable`。那张卡的 CLEAR 是 `provenance`。它不记录一次真机请求上的同一把钟，也不交出 send→first-output 的因果段。所以 RS-1 Soft-OK 不关闭 LR-1。本注不改 `benchmarks/ttft_cross_tool_provenance.py`，不改 `docs/research/ttft-cross-tool-provenance-2026-10-29.md`，也不改 RS-1 锁。

CLEAR 键是 `ttft_live_causal`。`clear_means` 是 `live same-request clock + send→first-output causal evidence`。`clear_does_not_mean` 是 `all cross-tool TTFT gaps gone; engine ranking; redo of RS-1 Soft-OK`。这不是“工具间 TTFT 差已经消失”，也不是引擎排名。

锁与入口：

- 锁：`researchy/ac-lock-2026-10-30-lr1-ttft-causal.md`
- Notion：https://app.notion.com/p/40991aaf20ca81019f75d4ed5a3d1632
- 对照表未解决行：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` 的「工具间 TTFT 差异」
- 汇总：`benchmarks/real_serving_validation_2026_10_28/RESULTS.md`
- 问题行：`researchy/real-serving-open-issues-map-2026-10-28.md`
- 当次采集：`RESULTS.md`、`vllm_seven_tool_results.md`、`sglang_seven_tool_results.md`

公式、单位和分母仍以 `docs/serving-benchmark-metrics.md` 与 `perf_benchmark/plugins/metrics/standard/formulas.py` 为准。本文不改它们。2026-10-28 的表不改。历史数字只留在原表里，不抄成新的实测 TTFT。

## 缺口

对照表仍写着：vLLM bench 在部分 C4 组明显较低，TPOT 接近。还缺的是同一请求时钟及发送/首输出语义的逐段对照。RS-1 把这个缺口标成来源不可比。LR-1 要的是审查者能在 tip 上跑、能查看的活证据契约。

各工具的原生首输出定义继续用 RS-1 的 `DEFINITIONS` 对象，不合并，不改写。perf-benchmark 不计 role-only。vLLM bench 在 2026-10-28 矩阵上的变体仍是 `unmapped`。AISBench 仍把 usage-only 算进去。谓词不同就不做减法。

## 契约

`benchmarks/ttft_live_causal.py` 只接受 `source=live` 的捕获：

- 同一个 `request_id`，`clock=shared_monotonic`，以及一把非空的 `clock_id`。
- `send` 与 `first_output` 是整数纳秒，后者不早于前者。跨度是这两个戳点的差。中间点缺失时，分解保持 `unobserved`，不补 0。
- `tool` 必须是已有原生定义的键。段上挂的是那一个工具的定义。
- `estimate`、`published_mean`、`provenance` 都拒绝。不把 156.392 或 72.765 写成测到的 TTFT。声明的毫秒数若与戳点不一致，拒绝，并且不采用那个声明。
- 两段只有在同一请求、同一把钟、同一个 `predicate_id` 上才记录残差。残差不是排名。`gaps_closed` 保持 false。
- 调用方写下 `formula_changed`、`engine_ranking` 或 `gaps_closed` 也不会把这些旗标打成 true。

默认报告的 `acceptance` 是 `not_yet_accepted`。`measured_ttft_ms` 为空。一条审查者交来的捕获可以出现在 `live` 下面，它不把 2026-10-28 的采集验收掉，也不把 `required_live_check.executed` 打成 true。

## 服务没开时

- 不传地址，或 `:30000` 连不上：`offline`，Soft-OK，`not_yet_accepted`。不新建 run id，不编造 TTFT。
- 端口开着：`live_check_not_executed`。不自动开一轮压测把卡涂绿。
- `required_live_check` 指向「同一请求时钟及发送/首输出语义的逐段对照，才能定位原因」。角色是 `required_not_measured`。

dig HOLD。不做 LR-2、LR-3，不做 W3-4 到 W3-7，不重开 Wave-2，不重开 homepage、dig、#91。软核心保持 tip 上的约 10963，不超过 11000，核心增量优先为 0。本模块在 `benchmarks/`，不增加 `perf_benchmark` 行。

Eng 在 Researchy CLEAR∥QA Mac 双绿之前保持 HOLD，不 squash。本变更不代替那两次审查，也不合并。

## 复算

```bash
uv run python benchmarks/ttft_live_causal.py
uv run pytest tests/performance/test_ttft_live_causal.py tests/performance/test_ttft_cross_tool_provenance.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `ttft_live_causal`。`acceptance` 是 `not_yet_accepted`。`measured_ttft_ms` 为 null。`rs1_soft_ok_redone` 为 false。`engine_ranking` 为 false。`formula_changed` 为 false。`gaps_closed` 为 false。
