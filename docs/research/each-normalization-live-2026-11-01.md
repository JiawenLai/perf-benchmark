# 每个 normalization：真机重测，SGLang 然后 vLLM

日期：2026-11-01。基线 tip `c081f5e8483b1ff0ac3fd79adb42d08d701e3e5d`（#120 之后）。父 tip `cf546068dbeaa6587674fd0472e17a6f8b5c81d2`。Formal stamp tip 仍是 `0f3df1030814ebb73d1fb91023fa666712b03531`。Wave-4 已盖章全开。这是 W4-2，Wave-4 Formal 的最后一张卡。它不是 W4-1 的竞品对照，不是 W4-3 的 Observation 重测，也不是 W4-4 的 cache_salt 双跑。

2026-10-28 的 normalization 表留在原处：`benchmarks/real_serving_validation_2026_10_28/normalization_results.md`、`comparison_tables_and_open_issues.md` 的 Normalization 服务能力/模板限制、`RESULTS.md`。那些表是历史。它们记录当时的逐项结果，包括服务限制、模板限制和完整图超上下文。本注不改那些文件，也不把多轮 Soft-OK 拼成一次 43/43。历史表里的 43 不是本卡的通过率，也不是当前注册 catalog 的 Formal 结论。

CLEAR 键是 `each_normalization_live`。`clear_means` 是 `measured each-normalization live remasure with new run ids (host UP preferred); Soft-OK blocked_on_host is honesty only unless Eng accepts Formal Soft-OK`。`clear_does_not_mean` 是 `Soft-OK MATRIX / Soft-OK normalization tables alone; invent pass rates; rewrite 2026-10-28 tables; claim 43/43; Soft-OK blocked_on_host / no_host_requested alone while Eng prefers live; dig unlock; W4-1/W4-3/W4-4 redo`。

Soft-OK 只表示这次环境没有跑成重测。`formal_done` 保持 false。`formal_soft_ok` 为 false。`eng_allows_blocked_on_host_as_done` 为 false。`no_host_requested` 不等于 `host_unavailable`，也不等于 Formal Soft-OK。`pass_rate` 保持 null。null 不是 0，也不是通过。`claimed_43_of_43` 为 false。Eng 在 Researchy CLEAR∥QA Mac 双绿之前 HOLD，不 squash。dig HOLD。本锁不合并。

锁与入口：

- 锁：`researchy/ac-lock-2026-11-01-w4-2-each-normalization-live.md`
- Notion：https://app.notion.com/p/40a91aaf20ca8149acd4d1851888f654
- Epic：https://app.notion.com/p/40a91aaf20ca817ba41ce41ba6e5d6db
- 问题行：`researchy/real-serving-open-issues-map-2026-10-28.md` 的 W4-2
- 历史：`benchmarks/real_serving_validation_2026_10_28/normalization_results.md`
- 历史对照：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md`
- 历史汇总：`benchmarks/real_serving_validation_2026_10_28/RESULTS.md`
- 既有矩阵：`benchmarks/real_serving_validation_2026_10_28/normalization_matrix.py`。捕获适配 `adapt_matrix_row` 只接收新的 `run-w4-` 行。`prepared_only` 和已发表的 `run-…` id 拒绝。本模块不导入 `perf_benchmark`，默认路径不启动该矩阵。
- 证据目录：`qa/w4-2-each-normalization-live/`
- run id 铸造：`qa/w4-2-each-normalization-live/run-id-minting.md`
- 活主机：`http://100.113.93.11:30000`
- SGLang：`docker.xuanyuan.run/lmsysorg/sglang:latest`，前缀 `f832b5c39559`，容器名历史上是 `perf-validation-sglang`。前缀 `06e4f2ed21af` 拒绝。本环境没有 docker inspect，`image_verified` 为 false。
- vLLM：`docker.xuanyuan.run/vllm/vllm-openai:latest`。这里不填写镜像前缀。顺序是 SGLang，然后 vLLM。
- 探针模型：`Qwen3.5-4B`，`owned_by` `sglang`。探针不把端口切到 vLLM，也不启动 normalization。
- 在册范围：`perf_benchmark/plugins/normalization` 里 `@register_plugin` 的 name。Eng 可以用 `plugin_scope` 加 `scoped_by=eng` 收窄，也可以用 `engine_scope` 收成单引擎。收窄后未列入的插件标 `not_in_scope`，不补通过。

公式、单位和分母不在这张卡里改。历史表里的 PASS / FAIL 留在原表。本卡的产品标签是 `passed`、`fail`、`template_limit`、`context_exceed`、`unsupported`、`indeterminate`。历史表里的大写 `PASS` 不能直接当成这次的 `passed`。这些标签是一次捕获里的插件结果，不是环境 Soft-OK 路径。

## 缺口

Wave-4 要的是同一台 Windows Docker Formal 主机上先 SGLang、后 vLLM。同一组条件键覆盖在册的每个 normalization：模型、并发、EOS/输出上限、指标窗口。每个实际跑过的插件一个新的 `run-w4-` 加 12 位小写十六进制 run id。端口开着不够。`/v1/models` 与 `/metrics` 只说明探针能看见当前 SGLang。它们不产生通过率，也不启动 `normalization_matrix.py`。

## 契约

`benchmarks/each_normalization_live.py` 默认打到 `http://100.113.93.11:30000`。它只探针，不发压测，不启动 Observation，不启动竞品，不启动 normalization 矩阵。

- 不给主机地址：`blocked_on_host` / `no_host_requested`。这不等于 `host_unavailable`，也不等于 Formal Soft-OK。`formal_done` 为 false。
- 给了地址但连不上：`blocked_on_host` / `host_unavailable`。服务记录里有 `target`、`probe_result` 和 `probed_at`。
- 模型 HTTP 不是 200 是 `service_down`。模型名不符是 `model_mismatch`。探针看到的 `owned_by` 不是 `sglang` 是 `owned_by_mismatch`。`/metrics` 连不上是 `metrics_unreachable`。状态不是 200 或正文为空是 `metrics_off`。
- 模型与 metrics 都可用、这次没有捕获：`live_contrast_not_executed`。`pass_rate` 仍是 null。`claimed_43_of_43` 仍是 false。
- 捕获声明 `not_reproduced: true` 且没有插件行：`not_reproduced`。不发明通过率。
- 审查者交来的捕获只有 `source=live` 才进入记录。默认引擎顺序是 sglang 然后 vllm。Eng 单引擎必须写 `engine_scope` 与 `scoped_by=eng`。未写 `plugin_scope` 时，每个引擎都要覆盖当前 catalog 里的每一个插件。Eng 子集必须写 `plugin_scope` 与 `scoped_by=eng`。
- 诚实标签只接受 `passed`、`fail`（或 `failed`）、`template_limit`（或 `template-limit`）、`context_exceed`（或 `context-exceed`）、`unsupported`、`indeterminate`、`not_in_scope`。`passed` 不能带着 missing 字段。缺字段保持缺，不写成 0，也不写成通过。
- run id 必须匹配 `run-w4-` 加 12 位小写十六进制，彼此不同，并且不是 `normalization_results.md` 里已发表的 `run-…` id。铸造方式见证据目录。
- SGLang 的 `image_id` 必须含 `f832b5c39559`，且不是已发表的 `9c0bebd40abe` / `b5416a515191` / `06e4f2ed21af`。vLLM 必须使用上面的镜像仓库，并自带一个非历史 image id。本模块不编造 vLLM 前缀。
- 捕获里若给出非空的 `pass_rate`，拒绝，理由 `invented_pass_rate`。`43/43`、`claim_43_of_43` 或 `passed_count=43` 拒绝，理由 `claim_43_of_43_refused`。`formal_done: true` 或 `eng_accepts_formal_soft_ok: true` 拒绝，理由 `formal_done_refused`。`source` 为 normalization_results / 2026-10-28 / soft_ok_matrix / prepared_only 拒绝。
- 同一条件键是 `model`、`concurrency`、`output_cap`、`eos`、`metric_window`。引擎之间不一致则拒绝，理由 `same_condition_mismatch`。
- 记下来的捕获出现在 `live` 下面，`outcome` 为 `live_remeasure_recorded`。`acceptance` 仍是 `not_yet_accepted`。`required_host.executed` 与 `normalization_executed` 仍是 false。`formal_done` 仍是 false。它不改 2026-10-28 的表，也不把 Formal W4-2 关掉。插件诚实标签留在 `honesty` 里，不升成环境 Soft-OK，也不升成 43/43。

`adapt_matrix_row` 把 `normalization_matrix.py` 新跑出来的一行收成捕获格子：`passed` 保持 `passed`，`failed` 默认是 `fail`，审查者可以把它标成 `template_limit`、`unsupported` 或 `indeterminate`，`unsupported_context` 收成 `context_exceed`。失败行标成 `passed` 会拒绝。`prepared_only` 拒绝。已发表 run id 拒绝。

dig HOLD。不重做 W4-1、W4-3 或 W4-4，不做 homepage、Alloy 或 weekly docs，不收 Codex 残留，不改公式。软核心保持 tip 上的 10963，不超过 11000，核心增量为 0。本模块在 `benchmarks/`，不增加 `perf_benchmark` 行。

活体 Formal 重测（Windows Docker xuanyuan，SGLang 然后 vLLM）是本草案之后的 SWE 工作。本草案交付契约和 Soft-OK 路径。Researchy CLEAR∥ 与 QA Formal CLEAR∥Mac 双绿之前 HOLD squash。

## 复算

```bash
uv run python benchmarks/each_normalization_live.py --no-probe --output qa/w4-2-each-normalization-live/soft-ok-no-host.json
uv run pytest tests/performance/test_each_normalization_live.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `each_normalization_live`。`acceptance` 是 `not_yet_accepted`。不给主机时 `reason` 是 `no_host_requested`。主机不可达时 `reason` 是 `host_unavailable`。主机能回答 models 和 metrics 时 `outcome` 是 `live_contrast_not_executed`。`formal_done` 为 false。`pass_rate` 为 null。`claimed_43_of_43` 为 false。`zero_claim` 为 false。`null_metrics_as_zero` 为 false。`soft_ok_closes_formal` 为 false。`matrix_reused_as_formal` 为 false。`historical_table_is_formal_proof` 为 false。`normalization_executed` 为 false。
