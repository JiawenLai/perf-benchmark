# AISBench 一次停滞：Wave-3 Formal 重测

日期：2026-11-03。基线 tip `699f8660275dd8fdfc13a34783c8a557cbc69262`（短 SHA `699f8660`，master 在 #126 W3-4 Formal Done 之后）。这是 W3-5，不是 RS-3 Soft-OK 的重做，也不是 GuideLLM 15/16。

RS-3 的 CLEAR 是当时的 Soft-OK：只观察的等待点标签、harness 上限说明、离线 Soft-OK。`cause` 是 `unproven`，`wait_point` 是 `unlocalized`，没有新的 live AISBench Formal run id。那张卡和 #105 保持关闭。文件留在原来的路径。本注不改它们，也不把它们写成这张卡的 Formal 证明。

CLEAR 键是 `aisbench_stall_waitpoint_live`。`clear_means` 是 `measured wait-point / root-cause honesty (or honest not_reproduced) with live evidence + new run ids (host UP preferred; SGLang preferred); Soft-OK blocked_on_host is honesty only unless Eng accepts Formal Soft-OK`。`clear_does_not_mean` 是 `RS-3 Soft-OK / #105 observe-only reuse alone; claim 普遍不兼容; invent root-cause; rewrite POST12/RECV11/~660s/无终报; Soft-OK blocked_on_host / no_host_requested alone while Eng prefers live; W3-6/7; dig unlock`。

四条不等价：

- CLEAR≠RS-3 Soft-OK reuse
- CLEAR≠普遍不兼容
- CLEAR≠invent-root-cause
- CLEAR≠rewrite-history

Soft-OK≠Formal。`formal_done` 保持 false。`eng_accepts_soft_ok_formal` 即使出现在捕获里，也不把 `soft_ok_closes_formal` 打开。Eng 在 Researchy CLEAR∥QA Mac 双绿之前 HOLD，不 squash。本环境没有跑 Windows Docker 上的 live 重测，所以这里没有新的 Formal run id，也不把卡涂绿。

锁在 Researchy 盒子里，不在这个仓库提交中：

- 锁：`researchy/ac-lock-2026-11-03-w3-5-aisbench-stall-waitpoint-live.md`
- 锁 sha256：`4a353a6f34726f381164246937d78a0e6cdbd45d35d0284ae2c439d651aebf1d`
- Notion：https://app.notion.com/p/40991aaf20ca81c38982e13409062d94
- 对照表未解决行：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` 的「AISBench 一次停滞」
- 矩阵单元格：同文件 SGLang AISBench 随机 C1 的 `— / 16`，「R1 取消、无终报；R2 通过」
- 汇总：`benchmarks/real_serving_validation_2026_10_28/RESULTS.md`（11 个原生成功后取消、不补成 16、不能据此归因为整个平台不可用）
- 采集：`benchmarks/real_serving_validation_2026_10_28/sglang_seven_tool_results.md`（POST12/RECV11、659.75 秒、没有原生最终报告）
- RS-3，只作已发表 Soft-OK：`researchy/ac-lock-2026-10-29-rs3-aisbench-stall.md`、`researchy/clear-2026-10-29-pr105-rs3-aisbench-stall.md`（#105）
- RS-3 标签与说明：`benchmarks/aisbench_stall_wait_point.py`、`docs/research/aisbench-stall-wait-point-2026-10-29.md`

2026-10-28 的表、RESULTS 取消格和 POST 12 / RECV 11 / 约 660 秒 / 无终报不改。本注不把 11 条补成 16。

## 缺口

已发表的 SGLang 随机 C1 R1 AISBench，案例 `r01-random-c1-aisbench`：原生 11 条成功，服务侧 POST 12 / RECV 11，操作者约 660 秒（采集写 659.75 秒）后取消独立进程组，没有最终报告。后续 AISBench 组完成，只作对照，不擦掉 R1。vLLM 矩阵没有复现这一次，也只作对照。

W3-5 要的是同一形状在 Windows Docker xuanyuan Formal 主机上重跑，给出新的 Formal run id（优先 `run-w3-`），以及 live 路径上可审计的等待点或停滞现场：客户端仍在等、适配器超时、harness 悬挂、服务侧 RECV 缺口、操作者取消边界，或诚实的未复现。命名现场不是已经证明的根因。`cause` 保持 `unproven`，`proves_cause` 保持 false。RS-3 的离线标签没有这组 run id，也没有这台主机的镜像出处。

## 契约

`benchmarks/aisbench_stall_wait_point.py --formal` 默认不探测、不启动容器、不改 240 秒和 1860 秒的等待上限。没有捕获时 `outcome` 是 `live_contrast_not_executed`，`formal_done` 为 false，`live_remeasure_recorded` 为 false，`run_id` 为空。历史 11 / POST 12 / RECV 11 / 659.75 秒 / 无终报写在 `historical_case`，`rewritten` 为 false，和这次捕获的计数分开。

- `source=rs3_soft_ok` / `pr105` / `#105` / `wait_point` 拒绝，理由 `rs3_soft_ok_is_not_formal_remeasure`。不把 RS-3 重做成 Formal。
- 捕获若要求改写历史、覆盖已发表案例、把 11 补成 16，或改掉 659.75 秒，拒绝，理由 `history_stays`。输出里的 `history_rewritten` 与 `filled_to_16` 保持 false。
- 调用方写下具体 `cause`，或 `proves_cause: true`，拒绝，理由 `invented_root_cause`。普遍不兼容的措辞拒绝，理由 `fleet_claim_refused`。输出里的 `general_incompatibility` 保持 false。
- 调用方写下 `formal_done: true` 时拒绝，理由 `formal_done_refused`。
- `no_host_requested` 只是 Soft-OK 诚实记录。它不是 `host_unavailable`，也不是 Formal Soft-OK。
- `blocked_on_host` / `service_down` 不新建 run id，不把 `formal_done` 设为 true。即使捕获写了 Eng 接受，`soft_ok_closes_formal` 仍是 false。
- `host_unavailable` 必须带 `probed_at`、`target`、`probe_result`。缺任何一项就拒绝，不把它涂成探活失败。
- 没有 live 出处的 `not_reproduced` 拒绝，理由 `not_reproduced_requires_live_provenance`。不把它当成已经重跑过。
- live 捕获要同时有：`source=live`，新的 `run-w3-` run id（或 Eng 点名的 `run-` id），SoT 镜像，`host=windows_docker`。已发表的 `r01-random-c1-aisbench` 和其余七个已发表 id 不能当作新 id。
- 镜像顺序：`docker.xuanyuan.run/lmsysorg/sglang:latest`，然后 `docker.xuanyuan.run/vllm/vllm-openai:latest`。优先 SGLang 家族。其它镜像拒绝。
- 终报为 true、等待点保持 `unlocalized`：`outcome` 是 `not_reproduced`。不补隔离，不写成「从未发生」。历史 R1 仍在。
- 终报为 false 且计数正好是 11 / 12 / 11：`outcome` 是 `live_same_pattern`。`stall_site` 可以是 `client_wait`、`adapter_timeout`、`harness_hang`、`server_recv_gap`、`operator_cancel_boundary` 或诚实的 `unlocalized`。站点是观察，不是根因。
- 终报为 false 但计数不齐：`honest_residual`。不把缺的 POST、RECV 或成功数填成 11 / 12 / 11。
- 计数和已发表案例不同：`different_incomplete_case`。不改写成 11 / 12 / 11。
- 耗时只有 `elapsed_measured: true` 的精确十进制字符串才留下。不测就不写。浮点秒拒绝，避免把 659.75 从二进制里再造一遍。
- 记下来的 live 捕获 `live_remeasure_recorded` 可以为 true，`acceptance` 仍是 `not_yet_accepted`，`formal_done` 仍是 false。它不把 2026-10-28 那一行验收掉，也不把 Formal W3-5 关掉。

适配器在 `PERF_BENCHMARK_AISBENCH_FORMAL=1` 时往 `adapter_result.json` 写入上述 card / clear 戳。戳不改超时默认值，不发请求，也不把 `formal_done` 设为 true。未设置时适配器结果与以前相同。

dig HOLD。不重开 W3-4 GuideLLM。不做 W3-6、W3-7，不做 homepage，不做 Codex #116，不做车队 AISBench 排名。软核心保持 tip 上的约 10963，不超过 11000，核心增量优先为 0。本模块在 `benchmarks/`，不增加 `perf_benchmark` 行。

## 复算

```bash
uv run python benchmarks/aisbench_stall_wait_point.py --formal
uv run pytest tests/performance/test_aisbench_stall_wait_point.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `aisbench_stall_waitpoint_live`。没有 live 捕获时 `outcome` 是 `live_contrast_not_executed`。`acceptance` 是 `not_yet_accepted`。`formal_done` 为 false。`live_remeasure_recorded` 为 false。`run_id` 为 null。`historical_case.native_success_partial` 为 11，`post` 为 12，`recv` 为 11，`cancel_elapsed_s` 为 `659.75`，`final_report` 为 false，`rewritten` 为 false。`cause` 为 `unproven`。`soft_ok_closes_formal` 为 false。`rs3_soft_ok_redone` 为 false。
