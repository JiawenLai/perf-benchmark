# 高并发、长稳态、尾延迟：Wave-3 Formal 重测

日期：2026-11-03。基线 tip `38e9f3bbf48248ccf488497ebc80688cd189eab3`（短 SHA `38e9f3bb`，master 在 #129 W3-6 Formal Done 之后，CLEAR=`agentx_fullgraph_context_live`）。这是 W3-7，不是 RS-11 Soft-OK 的重做，也不是 AgentX 完整图。

RS-11 / #109 的 CLEAR 是当时的 Soft-OK：`small_sample_not_fleet`，`scheduled_acceptance_pending`，`not_yet_accepted`。已发表样本仍是 C1/C4、每组 16 请求、两次重复。那张卡和 #109 保持关闭。文件留在原来的路径。本注不改它们，也不把它们写成这张卡的 Formal 证明。

CLEAR 键是 `concurrency_steady_tail_live`。`clear_means` 是 `scheduled same-condition high-concurrency / long steady-state / tail-latency live remasure on xuanyuan Windows Docker; live_remeasure_recorded with new run-w3- ids OR Eng-accepted Soft-OK residual (scheduled_acceptance_pending / small_sample_not_fleet / not_reproduced) with provenance; formal_done stays false until Formal CLEAR∥Mac dual-green`。`clear_does_not_mean` 是 `Soft-OK #109 / RS-11 observe-only reuse alone; C1/C4×16×2 = C1000 / GPU saturation / stable p99; invent p99 rankings from 16×2; invent C1000 PASS without an Eng/QA booked idle-machine run; rewrite 2026-10-28 tables or #109 Soft-OK labels as Formal proof; blocked_on_host / no_host_requested alone while Eng prefers live; reopen W3-4/W3-5/W3-6; dig unlock`。

五条不等价：

- CLEAR≠#109/RS-11 Soft-OK reuse
- CLEAR≠C1/C4×16×2=C1000/GPU saturation/stable p99
- CLEAR≠invented p99 ranking from 16×2
- CLEAR≠invented C1000 PASS without a booked idle-machine run
- CLEAR≠blocked_on_host/no_host_requested alone

Soft-OK≠Formal。`formal_done` 保持 false。`eng_accepts_soft_ok_formal` 即使出现在捕获里，也不把 `soft_ok_closes_formal` 打开。Eng 在 Researchy CLEAR∥QA Mac 双绿之前 HOLD，不 squash。本环境没有跑 Windows Docker 上的 live 重测，所以这里没有新的 Formal run id，也不把卡涂绿。

锁在 Researchy 盒子里，不在这个仓库提交中。本检出没有锁文件字节，所以不写 sha256：

- 锁：`researchy/ac-lock-2026-11-03-w3-7-concurrency-steady-tail-live.md`
- Notion：https://app.notion.com/p/40991aaf20ca819bb9e9c407c4a436c1
- 对照表未解决行：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` 的「高并发、长稳态、尾延迟」
- 对照表第 171 行仍写着：不能证明饱和吞吐、稳定 p99 或高并发能力
- 已发表摘要保持为：本次仅 C1/C4、16 请求、两重复
- 还缺的是：固定空闲压测机上的预定同条件验收；不把这批小样本当作 C1000、GPU 饱和或稳定 p99 结论
- 汇总：`benchmarks/real_serving_validation_2026_10_28/RESULTS.md`（样本量适合验证互操作及计算事实，不足以建立稳定性能排名；不据小样本给引擎或工具排性能名次；此次未运行与任务无关的 C1000 实时校准）
- RS-11，只作已发表 Soft-OK：`researchy/ac-lock-2026-10-29-rs11-concurrency-steady-tail.md`（#109）
- RS-11 标签与说明：`benchmarks/concurrency_steady_tail.py`、`docs/research/concurrency-steady-tail-2026-10-29.md`

2026-10-28 的表、#109 的 Soft-OK 标签、C1/C4×16×2 的形状不改。896 仍是串行小组的计划合计，不是并发，也不是尾部样本。

## 缺口

已发表矩阵是并发上限 1 和 4、每组 16 请求、两次重复。它不是 C1000，不是 GPU 饱和，也不是稳定 p99。还缺的是一次 xuanyuan Windows Docker Formal 主机上的预定同条件重测：事先排定、同一条件、固定空闲压测机。优先 SGLang 镜像 `docker.xuanyuan.run/lmsysorg/sglang:latest`，其次 vLLM 镜像 `docker.xuanyuan.run/vllm/vllm-openai:latest`。

RS-11 的离线标签没有新的 `run-w3-` id，也没有这台主机的镜像出处。单独复用 #109 的观察结果不是 Formal。`blocked_on_host` 和 `no_host_requested` 在 Eng 仍要求 live 时，单独出现也不是 Formal CLEAR。

## 契约

`benchmarks/concurrency_steady_tail.py --formal` 默认不探测、不启动容器、不跑高并发机群。没有捕获时 `outcome` 是 `live_contrast_not_executed`，`formal_done` 为 false，`live_remeasure_recorded` 为 false，`run_id` 为空。历史 C1/C4×16×2 写在 `historical_batch`，`rewritten` 为 false，`counts_as_formal` 为 false，和这次捕获的 run id 分开。

- `source=rs11_soft_ok` / `pr109` / `#109` / `concurrency_steady_tail` 拒绝，理由 `rs11_soft_ok_is_not_formal_remeasure`。不把 RS-11 重做成 Formal。
- 改写 2026-10-28 的表、改掉「本次仅 C1/C4、16 请求、两重复」、把历史形状改成别的并发或请求数、或把 #109 Soft-OK 写成 Formal 证明，拒绝，理由 `history_stays`。
- 把这批小样本外推成 C1000、把 896 当成并发、或改写 C1/C4×16×2，拒绝，理由 `small_sample_extrapolation_forbidden`。机群口吻拒绝，理由 `fleet_claim_refused`。
- 写下 p99 数字或 p99 排名，拒绝，理由 `invented_p99`，数字不进入结果。不从 16×2 编排名。
- 写下 C1000 通过，拒绝，理由 `invented_c1000`。没有 Eng/QA 预定的空闲机运行出处时不能发明通过；即便捕获把预约四项写全，本契约也不把 `c1000_passed` 设为 true。预约不是通过。
- 写下 GPU 饱和或稳定 p99，拒绝，理由分别是 `invented_gpu_saturation`、`invented_stable_p99`。已发表的否定句仍可留下，不会被当成宣称通过。
- 把高并发、长稳态或尾延迟验收写成已经通过，或把 `acceptance` 写成 `accepted`，拒绝，理由 `acceptance_not_granted`。
- 调用方写下 `formal_done: true` 时拒绝，理由 `formal_done_refused`。
- `no_host_requested` 只是诚实记录。它不是 `host_unavailable`，也不是 Formal CLEAR。
- `blocked_on_host` / `service_down` 不新建 run id，不把 `formal_done` 设为 true。即使捕获写了 Eng 接受，`soft_ok_closes_formal` 仍是 false。Eng 此时要的是 live。
- `host_unavailable` 必须带 `probed_at`、`target`、`probe_result`。
- 没有 live 出处的 `not_reproduced`，或只有残余标签、没有 `source=live`，拒绝，理由分别是 `not_reproduced_requires_live_provenance`、`residual_requires_live_provenance`。
- live 捕获要同时有：`source=live`，新的 `run-w3-` run id（或 Eng 点名的 `run-` id），SoT 镜像，`host=windows_docker`。`#109`、`concurrency_steady_tail` 和 `run-rs` 前缀不能当作新 id。
- 镜像顺序：`docker.xuanyuan.run/lmsysorg/sglang:latest`，然后 `docker.xuanyuan.run/vllm/vllm-openai:latest`。优先 SGLang 家族。其它镜像拒绝。预约只写了一部分时拒绝，理由 `booked_idle_machine_unproven`。
- 出处齐全时 `live_remeasure_recorded` 为 true。`outcome` 是调用方点名的 `scheduled_acceptance_pending`、`small_sample_not_fleet` 或 `not_reproduced`；没有点名时记 `scheduled_acceptance_pending`。`acceptance` 仍是 `not_yet_accepted`，`formal_done` 仍是 false，`c1000_passed`、`gpu_saturated`、`stable_p99`、`ranked` 仍是 false，`p99` 仍为空。它不把 2026-10-28 那一行验收掉，也不把 Formal W3-7 关掉。

`third_party/agentx-harness/`、`qa/`、`qa-artifacts/` 和 `researchy/` 留在本机。捕获若要求推送它们，拒绝，理由 `local_only_tree`。`--formal` 也不往这些目录或 2026-10-28 的已发表报告里写结果。

dig HOLD。不重开 W3-4、W3-5、W3-6。不做 homepage。不做 Codex #116。不做 weekly deltas。软核心保持 tip 上的约 10963，不超过 11000，核心增量优先为 0。本模块在 `benchmarks/`，不增加 `perf_benchmark` 行。

## 复算

```bash
uv run python benchmarks/concurrency_steady_tail.py --formal
uv run pytest tests/performance/test_concurrency_steady_tail.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `concurrency_steady_tail_live`。没有 live 捕获时 `outcome` 是 `live_contrast_not_executed`。`acceptance` 是 `not_yet_accepted`。`formal_done` 为 false。`live_remeasure_recorded` 为 false。`run_id` 为 null。`historical_batch.shape` 为 `C1/C4×16×2`，`counts_as_formal` 为 false，`rewritten` 为 false。`comparison_line_171.line` 为 171，`present_on_line` 为 true。`c1000_passed` 为 false。`gpu_saturated` 为 false。`stable_p99` 为 false。`p99` 为 null。`ranked` 为 false。`soft_ok_closes_formal` 为 false。`rs11_soft_ok_redone` 为 false。`lock_sha256` 为 null。
