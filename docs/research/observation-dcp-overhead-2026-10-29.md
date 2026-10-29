# Observation 深度与开销：DCP 能力与开/关对照

日期：2026-10-29。基线 tip `df982c9e1b1400d7c39b7e5b19f18f6a0a635c74`（#105 RS-3 之后的 master）。Wave-2 Eng 顺序第 3 张，在 #104 RS-1 与 #105 RS-3 之后。

这张卡只回答两件事：文档里的那台 WSL 主机上，DCP profiling 到底支不支持；Observation 开和关的同条件开销，有没有已经验收的对照。CLEAR 指这两件事写得诚实，并且 Researchy CLEAR∥QA Mac 可以按本仓库的契约重跑。CLEAR 不是「must get DCP working on WSL」，也不是「profiling 已经支持」或「开销为零」。

锁与入口：

- 锁：`researchy/ac-lock-2026-10-29-rs9-observation-dcp-overhead.md`
- Notion：https://app.notion.com/p/40891aaf20ca81209a0ac75fed8d4550
- Epic：https://app.notion.com/p/40891aaf20ca819a9cbff4c1afdb0550
- 对照表：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md`
- 汇总：`benchmarks/real_serving_validation_2026_10_28/RESULTS.md`
- 问题行：`researchy/real-serving-open-issues-map-2026-10-28.md`
- 当次采集：`RESULTS.md`、`sglang_observation_cache_findings.md`、`observation.md`，以及七工具文件里「正式比较关闭 observation」的记录

公式、单位和分母不在这张卡里改。2026-10-28 的对照表不改。Alloy 指标改名已经在更早的修复里收口，这张卡不重做。

已发表摘要保持为：WSL DCGM 三字段 OK；DCP profiling 不支持；监控开/关同条件未验收。

## 已发表的监控链路

对照表仍未解决的那一行写的是：两引擎各 45 秒真实监控可用；WSL DCGM 基础 GPU 三字段通过，DCP profiling 不支持。还缺的是：需要支持 profiling 的环境；监控开/关同条件性能对照尚未验收。

采集里这是一台 Windows WDDM/WSL2 主机，GPU 为 RTX4070 Ti SUPER 16GiB，DCGM exporter 为 `4.6.1-4.8.4-distroless`。通过的基础字段是三个：

| 字段 | 已发表状态 |
| --- | --- |
| `DCGM_FI_DEV_GPU_UTIL` | 基础遥测通过 |
| `DCGM_FI_DEV_FB_USED` | 基础遥测通过 |
| `DCGM_FI_DEV_POWER_USAGE` | 基础遥测通过 |

这三个字段不是 DCP profiling，也不是 `DCGM_FI_PROF_*`。仓库里的 `deploy/gpu/dcgm-counters.csv` 只列基础遥测，文件头写明不采集 `DCGM_FI_PROF_*`。计数器名单里即使将来出现 PROF 名字，也不能把它写成这台 WSL 主机的 profiling 通过。

| 引擎 | Run | 已发表链路检查 | 服务字段 | 这能证明什么 |
| --- | --- | --- | --- | --- |
| SGLang 0.5.20 | `run-2809493ebe78` | 45 秒；15 个三组同时 available 的快照 | `sglang:num_running_reqs`、`sglang:num_queue_reqs` | 监控链路可用。未验证监控零开销 |
| vLLM 0.29.0 | `run-c640b25b6c5d` | 45 秒；15 个三组同时 available 的快照 | `vllm:num_requests_running`、`vllm:num_requests_waiting` | 监控链路可用。没有把监控通过解释成无性能开销 |

客户端、服务、GPU 的抓取时钟并非严格同步。`.scratch/real-serving-2026-10-28/` 下的证据目录只被引用，本标签器不读取它们，也不补写里面的数值。这是一个监控环境，不是机群结论。

## DCP：unsupported on WSL

DCP profiling 在这台已记录的 WSL 主机上标为 `unsupported` / `unavailable`。Soft-OK 文案就是 `unsupported on WSL`。

同时还要指向「需要支持 profiling 的环境」：一个确实支持 DCGM DCP profiling 的主机。这个指针的角色是 `required_not_measured`。它不带 DCP 样本数，不带 DCP 时长，`profiling_passed` 为 false。指出这样一台主机，不等于已经在上面跑过 profiling。

调用方如果把 `dcp_supported`、`profiling_passed`、三个基础字段本身，或任意 DCP 样本数 / 时长写成事实，标签器拒绝，理由是 `invented_dcp`。拒绝不把这些数写进结果。已发表环境标签仍是 `unsupported_on_wsl`。

## 开/关开销：尚未验收

正式七工具比较关闭了本工具 Observation，DCGM 容器保持同一运行状态。另外每引擎各有一轮独立的 45 秒诊断，Observation 开着，并发 1，数据耗尽后循环，并且关了请求 Trace。`observation.md` 写明这轮只验证诊断链路，不能用来证明 Observation 无性能开销，也不能和固定请求数的跨工具轮次混在一起统计。

所以已发表的开/关状态是：

| 侧 | 已发表事实 | 是不是同条件开销 |
| --- | --- | --- |
| 正式矩阵 | Observation 关，DCGM 仍在跑 | 否 |
| 诊断 Run | Observation 开，45 秒链路检查 | 否 |

`docs/request-analysis.md` 已有规则：服务/DCGM 的关闭对照必须真正关闭服务端采集，不能只停止 Alloy 抓取。这是以后对照要遵守的规则。2026-10-28 没有按这条规则交出同条件开销数字。已发表开销标签是 `not_yet_accepted`，`overhead_s` 为空，`zero_overhead` 为 false。监控链路可用不能升级成零开销。

复验契约：

- 不传服务地址，或 `:30000` 连不上：`offline`，Soft-OK。不写开销，不写 DCP 数，不启动 Observation。
- 端口开着：`live_contrast_not_executed`。不自动开一轮 Observation 机群运行。
- 只报告链路可用：`not_yet_accepted`，理由 `link_up_is_not_overhead`。
- 新尝试没有复现对照：`not_reproduced`，不补时长。
- 另一次同条件测量必须使用新的 run id，不能复用 `run-2809493ebe78` 或 `run-c640b25b6c5d`。开、关两侧都要明确，`overhead_measured` 为 true，`same_condition` 为 true，开销用精确十进制字符串或整数。浮点会被拒绝。这条调用方记录放在 `reverify` 里，不改写已发表的 `not_yet_accepted` 行。
- 就算调用方给出的精确差值是 `0`，`zero_overhead` 仍是 false。零开销不是这张卡的结论，更不能从「监控可用」推出来。直接写 `zero_overhead: true` 或「overhead is zero」会被拒绝。

## 不关闭、不重做

RS-1 与 RS-3 完成，不关闭 RS-9。#104、#105、#97、#99–#103 不在这张卡里重做。Alloy 改名保持 `out`，`reopened` 为 false。一张环境的监控事实不是机群结论。

Eng 在 Researchy CLEAR∥QA Mac 双绿之前保持 HOLD，不 squash；双绿之后再钉 sha。本变更不代替那两次审查。

## 复算

```bash
uv run python benchmarks/observation_dcp_overhead.py
uv run pytest tests/performance/test_observation_dcp_overhead.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `dcp_capability_and_overhead`。`clear_means` 是 `DCP capability honesty + Observation on/off overhead honesty`。`clear_does_not_mean` 是 `must get DCP working on WSL`。软核心应保持 tip 上的约 10963，不超过 11000，核心增量优先为 0。
