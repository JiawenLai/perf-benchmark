# GuideLLM 15/16 时序：Wave-3 Formal 重测

日期：2026-11-03。基线 tip `ad5bb36a0e04f19af633f43c3a8dddc9150916b2`（短 SHA `ad5bb36a`，#125 去掉未使用的 web launcher）。这是 W3-4，不是 RS-2 Soft-OK 的重做，也不是 #97 的交接对本身。

RS-2 的 CLEAR 是当时的 Soft-OK：handoff 一对目录加顺序轨迹，没有 live vLLM/GSM8K 原生重跑。那张卡和 #97 保持关闭，文件留在原来的路径，本注不改它们，也不把它们写成这张卡的 Formal 证明。

CLEAR 键是 `guidellm_15_16_timing_live`。`clear_means` 是 `measured GuideLLM 15→16 (or honest incomplete) with live timing evidence + new run ids (host UP preferred); Soft-OK blocked_on_host is honesty only unless Eng accepts Formal Soft-OK`。`clear_does_not_mean` 是 `RS-2 Soft-OK / #97 handoff alone; invent 16th request; HTTP200 starts = complete; exit0 = 16/16; Soft-OK blocked_on_host / no_host_requested alone while Eng prefers live; W3-5/6/7; dig unlock`。

四条不等价：

- CLEAR≠RS-2 Soft-OK reuse
- CLEAR≠HTTP200-start-complete
- CLEAR≠exit0-complete
- CLEAR≠handoff-only

Soft-OK≠Formal。`formal_done` 保持 false。`eng_allows_blocked_on_host_as_done` 不在这条路径上打开。Eng 在 Researchy CLEAR∥QA Mac 双绿之前 HOLD，不 squash。本环境没有跑 Windows Docker 上的 live 重测，所以这里没有新的 Formal run id，也不把卡涂绿。

锁在 Researchy 盒子里，不在这个仓库提交中：

- 锁：`researchy/ac-lock-2026-11-03-w3-4-guidellm-15-16-timing-live.md`
- Notion：https://app.notion.com/p/40991aaf20ca8111835ef3889ec7fb36
- 对照表未解决行：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` 的「GuideLLM 少收口 1 条」
- 问题事实：`benchmarks/real_serving_validation_2026_10_28/RESULTS.md` 约 L98（exit 0、15/16、`processing_requests=1`、HTTP 200 流启动）
- 审查：`benchmarks/real_serving_validation_2026_10_28/guidellm_final_update_review.md`
- 收口说明：`docs/guidellm-completion-shutdown.md`
- RS-2，只作已发表 Soft-OK：`researchy/ac-lock-2026-10-28-rs2-guidellm-completion.md`、`researchy/clear-2026-10-29-pr97-rs2-guidellm.md`（#97）

2026-10-28 的表、原生 15/16 报告和其中的 usage / token 不改。本注不补第 16 条请求。

## 缺口

已发表的 vLLM GuideLLM 原始 GSM8K C1 两组，以及修正 EOS 之后补充的随机 C1 R1、GSM8K C1 R1/R2，原生导出是 15/16。首轮 GSM8K C1 进程 exit 0，`processing_requests=1`，正式输入 1106 / 输出 1920。同时段服务日志有 16 条 HTTP 200 流启动。这些数字是历史，不是这次重测的结果。

W3-4 要的是同一份 max_requests=16 / 自然 EOS / 流式合同，在 Windows Docker xuanyuan Formal 主机上重跑，给出新的 Formal run id，以及 live 路径上的单调时序证据：要么导出 16 且结束时 `processing_requests=0`，要么保持诚实的未完成。RS-2 的 handoff 重放没有这组 run id，也没有这台主机的镜像出处。

## 契约

`benchmarks/guidellm_15_16_timing_live.py` 默认不探测、不启动容器。没有捕获时 `outcome` 是 `live_contrast_not_executed`，`formal_done` 为 false，`live_remeasure_recorded` 为 false，`run_id` 为空。历史 15/16 写在 `historical_native`，`rewritten` 为 false，和这次捕获的导出数分开。

- `source=rs2_soft_ok` / `pr97` / `#97` 拒绝，理由 `rs2_soft_ok_is_not_formal_remeasure`。`source=handoff` 拒绝，理由 `handoff_only_is_not_formal`。两条都不把 RS-2 重做成 Formal。
- 捕获若要求补上第 16 条、改写历史或覆盖原生报告，拒绝。输出里的 `invented_sixteenth`、`history_rewritten`、`native_report_rewritten` 保持 false。
- 调用方写下 `formal_done: true` 时拒绝，理由 `formal_done_refused`。数字不采用。
- `no_host_requested` 只是 Soft-OK 诚实记录。它不是 `host_unavailable`，也不是 Formal Soft-OK。
- `blocked_on_host` / `service_down` 不新建 run id，不把 `formal_done` 设为 true。即使捕获写了 Eng 接受，`soft_ok_closes_formal` 仍是 false。
- `host_unavailable` 必须带 `probed_at`、`target`、`probe_result`。缺任何一项就拒绝，不把它涂成探活失败。
- `not_reproduced` 与 `live_contrast_not_executed` 不补隔离、不涂绿。
- `drain_wait_expired` 保持未完成。有 live 轨迹和新 run id 时可以记成一次实测未完成，不能升成 16/16。
- live 捕获要同时有：`source=live`，新的 `run-w3-` run id（或 Eng 点名的 `run-` id），SoT 镜像，`host=windows_docker`，以及带 `mono_ns` 的轨迹。轨迹要含 `worker_group_patched` 和 `request_updates_return`。只有 handoff 事件不够。墙钟字段拒绝。
- 镜像顺序：`docker.xuanyuan.run/lmsysorg/sglang:latest`，然后 `docker.xuanyuan.run/vllm/vllm-openai:latest`。优先 vLLM 家族；Eng 可以只做单引擎。其它镜像拒绝。
- 导出数与 `processing_requests` 仍由原来的完整性函数计算。HTTP 200 流启动数和进程 exit 0 单独留下，不拿来把未完成改成完成。`http200_start_is_complete` 与 `exit0_is_16_of_16` 恒为 false。
- 记下来的 live 捕获 `live_remeasure_recorded` 可以为 true，`acceptance` 仍是 `not_yet_accepted`，`formal_done` 仍是 false。它不把 2026-10-28 那一行验收掉，也不把 Formal W3-4 关掉。

适配器继续使用历史的 `GUIDELLM__MAX_WORKER_PROCESSES=1` 和 `GUIDELLM__MP_POLL_INTERVAL=1`。poll 间隔不是 drain。子进程额外带上 W3-4 的 card / clear 环境变量，只为了在轨迹里留下 `formal_card`。导入 `guidellm.scheduler.worker_group` 时，`WorkerGroupState` 与 `WorkerProcessState` 哪个存在，就把另一个名字补到那个类上。这只消除类名差异，不改变 16/16 的判定，也不把 `formal_done` 设为 true。`completion-verdict.json` 仍然只读 `benchmarks.json`，并且 `live_remeasure_recorded` 为 false。

dig HOLD。不做 W3-5、W3-6、W3-7，不做 homepage，不做 Codex #116，不做 P1-G2，不重做 Wave-4。软核心保持 tip 上的约 10963，不超过 11000，核心增量优先为 0。本模块在 `benchmarks/`，不增加 `perf_benchmark` 行。QA 证据包留在本机 `qa/` 与 `qa-artifacts/`，不进 Git。

## 复算

```bash
python benchmarks/guidellm_15_16_timing_live.py
uv run pytest tests/performance/test_guidellm_completion_shutdown.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `guidellm_15_16_timing_live`。没有 live 捕获时 `outcome` 是 `live_contrast_not_executed`。`acceptance` 是 `not_yet_accepted`。`formal_done` 为 false。`live_remeasure_recorded` 为 false。`run_id` 为 null。`historical_native.exported_successes` 为 15，`rewritten` 为 false。`soft_ok_closes_formal` 为 false。`rs2_soft_ok_redone` 为 false。
