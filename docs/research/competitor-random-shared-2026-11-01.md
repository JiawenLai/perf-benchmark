# 竞品对照：随机生成与共数据集，SGLang 然后 vLLM

日期：2026-11-01。基线 tip `cf546068dbeaa6587674fd0472e17a6f8b5c81d2`（#119 之后）。父 tip `3912814131a924c42dda7c6b31564db170ee9b02`。Formal stamp tip 仍是 `0f3df1030814ebb73d1fb91023fa666712b03531`。Wave-4 已盖章全开。这是 W4-1，不是 W4-3 的 Observation 重测，不是 W4-4 的 cache_salt 双跑，也不是 W4-2 的 normalization。

2026-10-28 的七工具 MATRIX 留在原处：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md`、`RESULTS.md`、`sglang_seven_tool_results.md`、`vllm_seven_tool_results.md`。那些表是历史。它们覆盖随机生成和 GSM8K（当时七工具共同支持的数据集），但不是当前 Formal 主机上、按 SGLang 然后 vLLM、用新的 `run-w4-` 加 12 位小写十六进制 run id 做的竞品重测。本注不改那些文件，也不改 W4-3 / W4-4 的锁和 harness。

CLEAR 键是 `competitor_random_shared`。`clear_means` 是 `measured competitor compare remasure (random + shared datasets) with new run ids (host UP preferred); Soft-OK blocked_on_host is honesty only unless Eng accepts Formal Soft-OK`。`clear_does_not_mean` 是 `Soft-OK MATRIX alone; invent pass rates; rewrite 2026-10-28 tables; Soft-OK blocked_on_host / no_host_requested alone while Eng prefers live; W4-2/W4-3/W4-4 redo`。

Soft-OK 只表示这次没有跑成对照。`formal_done` 保持 false。`formal_soft_ok` 为 false。`eng_allows_blocked_on_host_as_done` 为 false。`no_host_requested` 不等于 `host_unavailable`，也不能把这张卡涂成 Formal。Eng 在 Researchy CLEAR∥QA Mac 双绿之前 HOLD，不 squash。本锁不合并。

锁与入口：

- 锁：`researchy/ac-lock-2026-11-01-w4-1-competitor-random-shared.md`
- Notion：https://app.notion.com/p/40a91aaf20ca81aebeb0de5f06d46a59
- Epic：https://app.notion.com/p/40a91aaf20ca817ba41ce41ba6e5d6db
- 问题行：`researchy/real-serving-open-issues-map-2026-10-28.md` 的 W4-1
- 历史：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md`
- 证据目录：`qa/w4-1-competitor-random-shared/`
- run id 铸造：`qa/w4-1-competitor-random-shared/run-id-minting.md`
- 活主机：`http://100.113.93.11:30000`
- SGLang：`docker.xuanyuan.run/lmsysorg/sglang:latest`，前缀 `f832b5c39559`，容器名历史上是 `perf-validation-sglang`。前缀 `06e4f2ed21af` 拒绝。本环境没有 docker inspect，`image_verified` 为 false。
- vLLM：`docker.xuanyuan.run/vllm/vllm-openai:latest`。这里不填写镜像前缀。
- 探针模型：`Qwen3.5-4B`，`owned_by` `sglang`。探针不把端口切到 vLLM。
- 共数据集：历史 MATRIX 的共同数据集是 GSM8K。捕获里用 `gsm8k`，或 `shared` 且 `dataset_id` 为 `gsm8k`。Eng 若改用另一份共同支持的数据集，用 `shared` / `dataset_id=other` 并写 `documented_as`。`random` 不能冒充共数据集。

公式、单位和分母不在这张卡里改。历史矩阵里的 TTFT、E2E、TPOT 只留在原表，不抄成这次重测的数字，也不合成通过率。`pass_rate` 保持 null。null 不是 0，也不是通过。

## 缺口

Wave-4 要的是同一台 Formal 主机上先 SGLang、后 vLLM。每个引擎都要有随机生成，以及一份共支持数据集。每一侧至少有 perf-benchmark 和一名竞品（vLLM bench、SGLang bench、EvalScope、AISBench、GuideLLM、AIPerf；Eng 可以收窄子集）。每个实际跑过的格子一个新的 `run-w4-` 加 12 位十六进制 run id。端口开着不够。`/v1/models` 与 `/metrics` 只说明探针能看见当前 SGLang，不产生通过率，也不启动竞品进程。

## 契约

`benchmarks/competitor_random_shared.py` 默认打到 `http://100.113.93.11:30000`。它只探针，不发压测，不启动 Observation，不启动竞品适配器。

- 不给主机地址：`blocked_on_host` / `no_host_requested`。这不是 `host_unavailable`，也不是 Formal Soft-OK。`formal_done` 为 false。
- 给了地址但连不上：`blocked_on_host` / `host_unavailable`。服务记录里有 `target`、`probe_result` 和 `probed_at`。
- 模型 HTTP 不是 200 是 `service_down`。模型名不符是 `model_mismatch`。探针看到的 `owned_by` 不是 `sglang` 是 `owned_by_mismatch`。`/metrics` 连不上是 `metrics_unreachable`。状态不是 200 或正文为空是 `metrics_off`。
- 模型与 metrics 都可用、这次没有捕获：`live_contrast_not_executed`。这是主机开着时的路径。`pass_rate` 仍是 null。不把卡涂绿。
- 捕获声明 `not_reproduced: true` 且没有矩阵数字：`not_reproduced`。不发明通过率。
- 审查者交来的捕获只有 `source=live` 才进入记录。默认引擎顺序是 sglang 然后 vllm。Eng 单引擎必须写 `engine_scope` 与 `scoped_by=eng`。每个引擎都要有 `random` 和一份共数据集。工具集合在引擎与数据集之间相同。未跑的工具标 `not_in_scope`，不补通过。
- 完整性只接受 `passed`、`failed`、`indeterminate`、`tool_limit`、`missing`、`not_in_scope`。`passed` 必须有非负整数 `succeeded` 和 `failed`，并且 `missing` 为空。缺字段保持缺，不写成 0，也不写成通过。
- run id 必须匹配 `run-w4-` 加 12 位小写十六进制，彼此不同，并且不是已发表的 `run-…` id。铸造方式见证据目录。
- SGLang 的 `image_id` 必须含 `f832b5c39559`，且不是已发表的 `9c0bebd40abe` / `b5416a515191` / `06e4f2ed21af`。vLLM 必须使用上面的镜像仓库，并自带一个非历史 image id。本模块不编造 vLLM 前缀。
- 捕获里若给出非空的 `pass_rate`，拒绝，理由 `invented_pass_rate`。`formal_done: true` 或 `eng_accepts_formal_soft_ok: true` 拒绝，理由 `formal_done_refused`。`source` 为 MATRIX / 2026-10-28 / seven_tool 拒绝，理由 `soft_ok_matrix_is_not_wave4`。
- 记下来的捕获出现在 `live` 下面，`outcome` 为 `live_remeasure_recorded`。`acceptance` 仍是 `not_yet_accepted`。`required_host.executed` 与 `comparison_executed` 仍是 false。`formal_done` 仍是 false。它不改 2026-10-28 的表，也不把 Formal W4-1 关掉。

dig HOLD。不做 W4-2，不重做 W4-3 或 W4-4，不做 homepage、Alloy 或 weekly docs，不收 Codex 残留。软核心保持 tip 上的 10963，不超过 11000，核心增量为 0。本模块在 `benchmarks/`，不增加 `perf_benchmark` 行。

## 复算

```bash
uv run python benchmarks/competitor_random_shared.py --no-probe --output qa/w4-1-competitor-random-shared/soft-ok-no-host.json
uv run pytest tests/performance/test_competitor_random_shared.py tests/performance/test_cache_salt_prefix_dual_run.py tests/performance/test_observation_on_off_remeasure.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `competitor_random_shared`。`acceptance` 是 `not_yet_accepted`。不给主机时 `reason` 是 `no_host_requested`。主机不可达时 `reason` 是 `host_unavailable`。主机能回答 models 和 metrics 时 `outcome` 是 `live_contrast_not_executed`。`formal_done` 为 false。`pass_rate` 为 null。`zero_claim` 为 false。`null_metrics_as_zero` 为 false。`soft_ok_closes_formal` 为 false。`matrix_reused_as_formal` 为 false。`comparison_executed` 为 false。
