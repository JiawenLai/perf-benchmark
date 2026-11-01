# Observation 开/关：metrics 开着的 Wave-4 重测

日期：2026-11-01。基线 tip `8d511c8c5304fcc7543f3a3420bcb76a463c0aa6`（#113 文档同步，叠在 #111 上；其下 Formal stamp tip 是 `0f3df1030814ebb73d1fb91023fa666712b03531`，#117 LR-3 之后）。tip 只因文档 #111 与 #113 前移。这是 W4-3，不是 LR-2 / #116，也不是 RS-9 Soft-OK 的重做。

LR-2 的 CLEAR 是 `obs_on_off_overhead`：同条件开/关开销数字，或诚实的 `blocked_on_host`。RS-9 的 CLEAR 是 `dcp_capability_and_overhead`。两张卡保持关闭。本注不改 `benchmarks/observation_live_overhead.py`，不改 `docs/research/observation-live-overhead-2026-10-30.md`，不改 LR-2 锁，也不改 RS-9 的三个文件。`docs/observation.md` 只作指针：SGLang 按版本启用 `--enable-metrics`。本文不改那份产品文档，也不改 #111 / #113 的文档同步。

CLEAR 键是 `obs_on_off_remeasure`。`clear_means` 是 `live same-condition Observation on/off remeasure with metrics on (new Wave-4 run ids), or honest blocked_on_host with formal_done false`。`clear_does_not_mean` 是 `Soft-OK blocked_on_host closes Formal; overhead is zero; redo of LR-2 or RS-9; docs #111/#113 creep`。

Soft-OK `blocked_on_host` 只表示这台环境没有跑成对照。`formal_done` 保持 false。`eng_allows_blocked_on_host_as_done` 为 false。Eng 在 Researchy CLEAR∥QA Mac 双绿之前 HOLD，不 squash。本锁不合并。

锁与入口：

- 锁：`researchy/ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md`
- Notion：https://app.notion.com/p/40a91aaf20ca81e187d1e3569044bdbf
- 对照表未解决行：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` 的「Observation 深度与开销」
- 问题行：`researchy/real-serving-open-issues-map-2026-10-28.md` 的 W4-3
- LR-2：`researchy/ac-lock-2026-10-30-lr2-obs-overhead.md`、`benchmarks/observation_live_overhead.py`、`docs/research/observation-live-overhead-2026-10-30.md`
- RS-9：`researchy/ac-lock-2026-10-29-rs9-observation-dcp-overhead.md`
- 产品 Observation 指针：`docs/observation.md`
- 活主机：`http://100.113.93.11:30000`
- 镜像：`docker.xuanyuan.run/lmsysorg/sglang:latest`，前缀 `f832b5c39559`。前缀 `06e4f2ed21af` 拒绝。
- 容器名：`perf-validation-sglang`。模型 `Qwen3.5-4B`，`owned_by` `sglang`。

公式、单位和分母不在这张卡里改。2026-10-28 的表不改。历史开销只留在原表里，不抄成这次重测的数字。本环境没有 docker inspect 那个镜像，`image_verified` 为 false。

## 缺口

Wave-4 要的是同一台 xuanyuan SGLang、metrics 开着、新的 Wave-4 run id，Observation 开与关各一轮。LR-2 的契约没有这组 run id，也没有把 `--enable-metrics` 当作这次对照的门。端口开着不够。`/metrics` 返回 200 且正文非空只说明服务端 metrics 开着，不产生开销数字。

## 契约

`benchmarks/observation_on_off_remeasure.py` 默认打到 `http://100.113.93.11:30000`。

- 先请求 `GET /v1/models`，再请求 `GET /metrics`。连不上是 `blocked_on_host` / `host_unavailable`。模型 HTTP 不是 200 是 `service_down`。模型名或 `owned_by` 不符是 `model_mismatch` / `owned_by_mismatch`。`/metrics` 连不上是 `metrics_unreachable`。状态不是 200 或正文为空是 `metrics_off`。这些路径的 `overhead` 为空，`formal_done` 为 false，不新建 run id，不启动 Observation。
- 模型与 metrics 都可用、这次没有开/关一对：`live_contrast_not_executed`。不把卡涂绿。开着的端口不启动 Observation。
- 审查者交来的捕获只有 `source=live` 才进入开减关。开销沿用 LR-2 的同条件差：同一个 `condition_id`、`engine`、`model`、`workload_id`、`concurrency`、`metric`。`engine` 是 `sglang`，`model` 是 `Qwen3.5-4B`。两侧 `observation` 与 `server_collection` 必须真正开/关。只停 Alloy 拒绝。
- 额外的 Wave-4 门：`metrics_enabled` 为 true，两侧 `metrics` 为 `on`；`image_id` 含 `f832b5c39559` 且不含 `06e4f2ed21af`；两侧 run id 以 `run-w4-` 开头、彼此不同、不是已发表的 `run-2809493ebe78` 与 `run-c640b25b6c5d`。
- `formal_done: true` 拒绝，理由 `formal_done_refused`，数字不采用。`zero_overhead: true` 或 “overhead is zero” 拒绝。差恰好为 `0` 时可以记下该数字，`zero_overhead` 仍是 false，`formal_done` 仍是 false。
- `lr2` / `obs_on_off_overhead` 拒绝，理由 `lr2_is_not_wave4_remeasure`。`rs9` / `rs9_soft_ok` 拒绝，理由 `rs9_soft_ok_is_not_wave4_remeasure`。
- 记下来的一对出现在 `live` 下面，顶层可以带上那一对的差。`acceptance` 仍是 `not_yet_accepted`。`required_host.executed` 仍是 false。`formal_done` 仍是 false。它不把 2026-10-28 那一行验收掉，也不把 Formal W4-3 关掉。

dig HOLD。不做 W4-1、W4-2、W4-4，不做 homepage 或 dig，不改 #111 / #113 的文档。软核心保持 tip 上的约 10963，不超过 11000，核心增量优先为 0。本模块在 `benchmarks/`，不增加 `perf_benchmark` 行。

## 复算

```bash
uv run python benchmarks/observation_on_off_remeasure.py
uv run pytest tests/performance/test_observation_on_off_remeasure.py tests/performance/test_observation_live_overhead.py tests/performance/test_observation_dcp_overhead.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `obs_on_off_remeasure`。`acceptance` 是 `not_yet_accepted`。主机不可达时 `outcome` 是 `blocked_on_host`。`formal_done` 为 false。`overhead` 为 null。`zero_overhead` 为 false。`soft_ok_closes_formal` 为 false。`lr2_redone` 为 false。`rs9_soft_ok_redone` 为 false。
