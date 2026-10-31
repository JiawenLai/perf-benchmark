# Observation 开/关：同条件开销的活证据

日期：2026-10-30。基线 tip `9c42871c99cf1050087ef9ed73ff84684ad323ae`（#115 之后的 master）。这是 LR-2 / W3-2，不是 Wave-2 的诚实标签复做。

RS-9（#107）已经交付 Soft-OK：文档里的 WSL 主机上 DCP profiling 标成不支持，已发表的监控开/关对照标成尚未验收。那张卡的 CLEAR 是 `dcp_capability_and_overhead`。它不记录一次同条件开/关的开销数字，也不在这台主机跑不出对照时留下可复跑的 `blocked_on_host`。所以 RS-9 Soft-OK 不关闭 LR-2。本注不改 `benchmarks/observation_dcp_overhead.py`，不改 `docs/research/observation-dcp-overhead-2026-10-29.md`，也不改 RS-9 锁。这不是 RS-9 Soft-OK redo。

CLEAR 键是 `obs_on_off_overhead`。`clear_means` 是 `same-condition Observation on/off overhead number or honest blocked_on_host`。`clear_does_not_mean` 是 `overhead is zero; DCP works on WSL; redo of RS-9 Soft-OK`。这不是“开销为零”，也不是“DCP 在 WSL 上可用”。

锁与入口：

- 锁：`researchy/ac-lock-2026-10-30-lr2-obs-overhead.md`
- Notion：https://app.notion.com/p/40991aaf20ca8155ad4ceccb17758ebc
- 对照表未解决行：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` 的「Observation 深度与开销」
- 汇总：`benchmarks/real_serving_validation_2026_10_28/RESULTS.md`
- 问题行：`researchy/real-serving-open-issues-map-2026-10-28.md` 的 RS-9
- 当次采集：`RESULTS.md`、`sglang_observation_cache_findings.md`、`observation.md`，以及七工具文件里正式比较关闭 observation 的记录

公式、单位和分母不在这张卡里改。2026-10-28 的表不改。已发表摘要仍是：WSL DCGM 三字段 OK；DCP profiling 不支持；监控开/关同条件未验收。历史数字只留在原表里，不抄成新的实测开销。

## 缺口

对照表仍写着：两引擎各 45 秒真实监控可用；WSL DCGM 基础 GPU 三字段通过，DCP profiling 不支持。还缺的是支持 profiling 的环境，以及监控开/关同条件性能对照。RS-9 把这个缺口标成诚实的未验收。LR-2 要的是审查者能在 tip 上跑、能查看的活证据契约：同条件开销数字，或者诚实的 `blocked_on_host`。

正式矩阵把 Observation 关掉，DCGM 容器仍在跑。诊断 Run 把 Observation 打开，但是 45 秒、并发 1、数据耗尽后循环。那两轮不是同条件开销。链路可用不能升级成零开销，也不能升级成 DCP 通过。

## 契约

`benchmarks/observation_live_overhead.py` 只接受 `source=live` 的一对开/关：

- 同一个 `condition_id`，以及同一套 `engine`、`model`、`workload_id`、`concurrency`、`metric`。某一侧改了这些字段，就不是同条件。
- 开的一侧 `observation=on` 且 `server_collection=on`。关的一侧 `observation=off` 且 `server_collection=off`。只停 Alloy、服务端采集仍开着，拒绝，理由是 `alloy_stop_is_not_server_off`。
- 两侧 `value` 是精确十进制字符串或整数。开销是开减关，单位就是这个 `metric` 的单位。浮点拒绝。声明的开销若与两侧之差不一致，拒绝，并且不采用那个声明。
- 两侧 run id 必须是新的、彼此不同的。`run-2809493ebe78` 和 `run-c640b25b6c5d` 仍是已发表链路检查，不是这次对照。
- `estimate`、`published_link`、`rs9_soft_ok` 都拒绝。`link_up` 拒绝。`zero_overhead: true` 或 “overhead is zero” 拒绝。`dcp_supported` 或 `profiling_passed` 拒绝。调用方写下这些旗标也不会把 `zero_overhead` 或 `dcp_works_on_wsl` 打成 true。
- 两侧之差恰好是 `0` 时，数字可以记下，`zero_overhead` 仍是 false。零不是这张卡的结论。

默认报告的 `outcome` 是 `blocked_on_host`。`acceptance` 是 `not_yet_accepted`。`overhead` 为空。一条审查者交来的捕获可以出现在 `live` 下面，它不把 2026-10-28 的采集验收掉，也不把 `required_host.executed` 打成 true。

## 主机跑不了对照时

- 不传地址，或服务连不上：`blocked_on_host`，Soft-OK，`not_yet_accepted`。不新建 run id，不编造开销，不启动 Observation。
- 端口开着：`live_contrast_not_executed`，标签仍是 `blocked_on_host`。不自动开一轮监控把卡涂绿。
- `required_host` 指向「需要支持 profiling 的环境；监控开/关同条件性能对照尚未验收」。角色是 `required_not_measured`。

dig HOLD。不做 LR-3，不做 W3-4 到 W3-7，不重开 Wave-2，不重开 homepage、dig、#91，不做 Cobalt、#114、#115 的产品改动。软核心保持 tip 上的约 10963，不超过 11000，核心增量优先为 0。本模块在 `benchmarks/`，不增加 `perf_benchmark` 行。

Eng 在 Researchy CLEAR∥QA Mac 双绿之前保持 HOLD，不 squash。本变更不代替那两次审查，也不合并。

## 复算

```bash
uv run python benchmarks/observation_live_overhead.py
uv run pytest tests/performance/test_observation_live_overhead.py tests/performance/test_observation_dcp_overhead.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `obs_on_off_overhead`。`acceptance` 是 `not_yet_accepted`。`outcome` 是 `blocked_on_host`。`overhead` 为 null。`zero_overhead` 为 false。`dcp_works_on_wsl` 为 false。`rs9_soft_ok_redone` 为 false。
