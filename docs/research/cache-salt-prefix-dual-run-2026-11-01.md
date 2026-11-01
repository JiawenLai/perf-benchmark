# cache_salt 与另一前缀方案：Wave-4 Formal 双跑

日期：2026-11-01。基线 tip `3912814131a924c42dda7c6b31564db170ee9b02`（#118 之后）。Formal stamp tip 仍是 `0f3df1030814ebb73d1fb91023fa666712b03531`。Wave-4 已盖章全开。这是 W4-4，不是 W4-3 的 Observation 重测，也不是 LR-2 / #116 或 RS-9 的重做。

2026-10-28 的缓存表留在原处：`benchmarks/real_serving_validation_2026_10_28/cache_sglang_results.md`、`cache_vllm_results.md`、`cache_validation.py`。那些表是历史。它们没有在当前 Formal 主机上、按 SGLang 然后 vLLM 的顺序、用新的 `run-w4-` run id 重做 cache_salt 与另一方案。本注不改那些文件，也不改 W4-3 的锁和 harness。

CLEAR 键是 `cache_salt_prefix_dual_run`。`clear_means` 是 `Formal dual-run verifying cache_salt avoidance AND an alternate first_turn_prefix (or documented other) scheme on the live Formal host — SGLang then vLLM — with honest Soft-OK when host/contrast unavailable and formal_done false`。`clear_does_not_mean` 是 `Soft-OK blocked_on_host / no_host_requested alone closes Formal; inventing cache hit rates; treating Soft-OK as Formal Done`。

Soft-OK 只表示这次没有跑成对照。`formal_done` 保持 false。`eng_allows_blocked_on_host_as_done` 为 false。Eng 在 Researchy CLEAR∥QA Mac 双绿之前 HOLD，不 squash。本锁不合并。

锁与入口：

- 锁：`researchy/ac-lock-2026-11-01-w4-4-cache-salt-prefix.md`
- Notion：https://app.notion.com/p/40a91aaf20ca81ba9341d54fc60e3934
- 问题行：`researchy/real-serving-open-issues-map-2026-10-28.md` 的 W4-4
- 历史：`benchmarks/real_serving_validation_2026_10_28/cache_validation.md`
- W4-3 只作指针：`researchy/ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md`
- 活主机：`http://100.113.93.11:30000`
- SGLang：`docker.xuanyuan.run/lmsysorg/sglang:latest`，前缀 `f832b5c39559`，容器名历史上是 `perf-validation-sglang`。前缀 `06e4f2ed21af` 拒绝。
- vLLM：`docker.xuanyuan.run/vllm/vllm-openai:latest`。这里不填写镜像前缀。
- 探针模型：`Qwen3.5-4B`，`owned_by` `sglang`。探针不把端口切到 vLLM。

公式、单位和分母不在这张卡里改。历史命中数只留在原表里，不抄成这次双跑的数字。本环境没有 docker inspect 那个镜像，`image_verified` 为 false。

## 缺口

Wave-4 要的是同一台 Formal 主机上先 SGLang、后 vLLM。每个引擎都要有 cache_salt 规避，以及 first_turn_prefix 或一份写明的其他方案。每侧一个新的 `run-w4-` run id。端口开着不够。`/v1/models` 与 `/metrics` 只说明探针能看见当前 SGLang，不产生命中率，也不启动第二引擎。

## 契约

`benchmarks/cache_salt_prefix_dual_run.py` 默认打到 `http://100.113.93.11:30000`。它只探针，不发压测，不启动 Observation。

- 不给主机地址：`blocked_on_host` / `no_host_requested`。给了地址但连不上：`blocked_on_host` / `host_unavailable`。两条分开，都不把 `formal_done` 设为 true。
- 模型 HTTP 不是 200 是 `service_down`。模型名不符是 `model_mismatch`。探针看到的 `owned_by` 不是 `sglang` 是 `owned_by_mismatch`。`/metrics` 连不上是 `metrics_unreachable`。状态不是 200 或正文为空是 `metrics_off`。
- 模型与 metrics 都可用、这次没有双跑捕获：`live_contrast_not_executed`。这是主机开着时的路径。命中率和 overhead 仍是 null，不是 0。不把卡涂绿。
- 审查者交来的捕获只有 `source=live` 才进入记录。引擎顺序必须是 sglang 然后 vllm。每侧 scheme 是 `cache_salt`（历史 mode 名 `salt` 同一方案）加上 `first_turn_prefix`，或 `other` 且带非空 `documented_as`。两侧的另一方案必须相同。四个 run id 都以 `run-w4-` 开头、彼此不同，并且不是 2026-10-28 已发表的 id。
- SGLang 的 `image_id` 必须含 `f832b5c39559`，且不是已发表的 `9c0bebd40abe` / `b5416a515191` / `06e4f2ed21af`。vLLM 必须使用上面的镜像仓库，并自带一个非历史 image id。本模块不编造 vLLM 前缀。
- `cached_tokens` 缺省、`null` 或 `?` 保持未观测，不写成 0。非整数值拒绝，理由 `cached_token_not_integer`。显式整数 0 可以留下，`zero_claim` 仍是 false，顶层 `cache_hit_rate` 仍是 null。
- 捕获里若给出非空的 `cache_hit_rate`，拒绝，理由 `invented_cache_hit_rate`。overhead 为 0 拒绝，理由 `null_overhead_is_not_zero`。`formal_done: true` 拒绝，理由 `formal_done_refused`。
- 记下来的一对出现在 `live` 下面，`outcome` 为 `live_remeasure_recorded`。`acceptance` 仍是 `not_yet_accepted`。`required_host.executed` 与 `dual_run_executed` 仍是 false。`formal_done` 仍是 false。它不改 2026-10-28 的表，也不把 Formal W4-4 关掉。

dig HOLD。不做 W4-1、W4-2，不做 homepage 或 dig，不重做 Observation 重测，不收 #116 的 Codex 残留。软核心保持 tip 上的 10963，不超过 11000，核心增量为 0。本模块在 `benchmarks/`，不增加 `perf_benchmark` 行。

## 复算

```bash
uv run python benchmarks/cache_salt_prefix_dual_run.py
uv run pytest tests/performance/test_cache_salt_prefix_dual_run.py tests/performance/test_observation_on_off_remeasure.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `cache_salt_prefix_dual_run`。`acceptance` 是 `not_yet_accepted`。不给主机时 `reason` 是 `no_host_requested`。主机不可达时 `reason` 是 `host_unavailable`。主机能回答 models 和 metrics 时 `outcome` 是 `live_contrast_not_executed`。`formal_done` 为 false。`cache_hit_rate` 为 null。`overhead` 为 null。`zero_claim` 为 false。`null_metrics_as_zero` 为 false。`soft_ok_closes_formal` 为 false。`dual_run_executed` 为 false。
