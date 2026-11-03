# AgentX 完整图大上下文：Wave-3 Formal 重测

日期：2026-11-03。基线 tip `a18f6d311a8954fea9b7a70af8c3f6edce08f01f`（短 SHA `a18f6d31`，master 在 #127 W3-5 Formal Done 之后）。这是 W3-6，不是 RS-10 Soft-OK 的重做，也不是 AISBench 停滞。

RS-10 的 CLEAR 是当时的 Soft-OK：完整图在 32768 上标 `unsupported_context`，持续 replay 标 `policy_mismatch`。那张卡和 #108 保持关闭。文件留在原来的路径。本注不改它们，也不把它们写成这张卡的 Formal 证明。

CLEAR 键是 `agentx_fullgraph_context_live`。`clear_means` 是 `measured larger-context path OR Soft-OK unsupported_context with provenance when the ceiling stays 32768; continuous-replay same sample/cutoff/drain OR Soft-OK policy_mismatch / incomparable; live_remeasure_recorded with new run ids on xuanyuan Windows Docker (SGLang image first); Soft-OK blocked_on_host is honesty only unless Eng accepts Formal Soft-OK`。`clear_does_not_mean` 是 `RS-10 Soft-OK / #108 observe-only reuse alone; short-chain = full-graph; invent tok/s ranking across mismatched populations; invent context raise without Eng deploy; rewrite history peaks 149837/252709 or official4 vs tool8; push third_party/agentx-harness or qa/qa-artifacts; W3-7; dig unlock`。

五条不等价：

- CLEAR≠RS-10/#108 Soft-OK reuse
- CLEAR≠short-chain=full-graph
- CLEAR≠mismatched tok/s ranking
- CLEAR≠invented context raise
- CLEAR≠rewrite history peaks / official4 vs tool8

Soft-OK≠Formal。`formal_done` 保持 false。`eng_accepts_soft_ok_formal` 即使出现在捕获里，也不把 `soft_ok_closes_formal` 打开。Eng 在 Researchy CLEAR∥QA Mac 双绿之前 HOLD，不 squash。本环境没有跑 Windows Docker 上的 live 重测，所以这里没有新的 Formal run id，也不把卡涂绿。

锁在 Researchy 盒子里，不在这个仓库提交中：

- 锁：`researchy/ac-lock-2026-11-03-w3-6-agentx-fullgraph-context-live.md`
- 锁 sha256：`dceab78fdb8821efda09fc26429669b5d6f4827b28f7d960abf8395752aca9f9`
- Notion：https://app.notion.com/p/40991aaf20ca81688494f377d0a993f8
- 对照表未解决行：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` 的「AgentX 完整图与持续 replay」
- 已发表摘要保持为：安全有限链通过；完整图峰值 149837/252709 超过 32768；持续 replay 双方采样/截止取消与 drain 不同
- 汇总：`benchmarks/real_serving_validation_2026_10_28/RESULTS.md`
- 采集：`benchmarks/real_serving_validation_2026_10_28/agentx_findings.md`、`agentx_vllm_findings.md`（官方 4/1、输出 293；本工具 8/0、输出 602；不可排名）
- RS-10，只作已发表 Soft-OK：`researchy/ac-lock-2026-10-29-rs10-agentx-fullgraph-replay.md`（#108）
- RS-10 标签与说明：`benchmarks/agentx_fullgraph_replay.py`、`docs/research/agentx-fullgraph-replay-2026-10-29.md`

2026-10-28 的表、峰值 149837/252709、32768 窗口、官方 4/1 与本工具 8/0 不改。短链成功仍然不是完整图通过。

## 缺口

已发表的服务上下文是 32768。两份完整归档图的 input+output 峰值是 149837 和 252709，都超过这个窗口。持续 replay 的采样、截止取消和 drain 不一致，所以已发表 tok/s 不能排名。还缺的是一次 xuanyuan Windows Docker 上的 Formal 重测：要么测到 Eng 部署过的更大上下文，要么在天花板仍是 32768 时带出处写下 `unsupported_context`；并且要么采样、截止取消和 drain 三者一致，要么写下 `policy_mismatch` / 不可比较。

RS-10 的离线标签没有新的 `run-w3-` id，也没有这台主机的镜像出处。单独复用那张 Soft-OK 不是 Formal。

## 契约

`benchmarks/agentx_fullgraph_replay.py --formal` 默认不探测、不启动容器、不跑 AgentX 机群。没有捕获时 `outcome` 是 `live_contrast_not_executed`，`formal_done` 为 false，`live_remeasure_recorded` 为 false，`run_id` 为空。历史峰值和官方 4/1、本工具 8/0 写在 `historical_graph` 与 `historical_replay`，`rewritten` 为 false，和这次捕获的天花板、政策分开。

- `source=rs10_soft_ok` / `pr108` / `#108` / `full_graph_and_replay` 拒绝，理由 `rs10_soft_ok_is_not_formal_remeasure`。不把 RS-10 重做成 Formal。
- 短链、根诊断或 `full_graph_passed` 写成完整图通过，拒绝，理由 `short_chain_is_not_full_graph` 或 `invented_full_graph_pass`。`full_graph_passed` 在输出里保持 false。
- 捕获把上下文抬过 32768，但没有 `eng_deployed_context: true`，拒绝，理由 `invented_context_raise`。不发明一次没有 Eng 部署的上下文提升。
- Eng 部署为 true、`context_tokens` 大于 32768、但 `measured` 不是 true：拒绝，理由 `larger_context_unmeasured`。指针不是测量。
- 天花板恰好是 32768，并且 live 出处齐全：`context_verdict` 是 `unsupported_context`。这是带出处的 Soft-OK，不是完整图通过。归档峰值仍然超过窗口。捕获里即使写了 Eng 部署，天花板仍是 32768 时也不记成更大上下文。
- 采样、截止取消、drain 三个布尔必须同时给出。三者都为 true 才是 `same_policy`。任一为 false 是 `policy_mismatch`，`incomparable` 为 true。缺布尔是 `replay_policy_unproven`。口头 `same_policy` 与三个布尔不一致是 `same_policy_unproven`。
- 政策不一致时附上 tok/s、排名或「谁更快」，拒绝，理由 `mismatched_tok_s_not_comparable`，并且不保留这些数。同政策也不写出谁更快；`ranked` 保持 false。同政策下的精确十进制可以留下，浮点拒绝。已发表人口仍然 `published_populations_comparable: false`。
- 改写峰值、把历史窗口改掉、把官方 4/1 或本工具 8/0 改掉，拒绝，理由 `history_stays`。
- 调用方写下 `formal_done: true` 时拒绝，理由 `formal_done_refused`。
- `no_host_requested` 只是诚实记录。它不是 `host_unavailable`，也不是 Formal Soft-OK。
- `blocked_on_host` / `service_down` 不新建 run id，不把 `formal_done` 设为 true。即使捕获写了 Eng 接受，`soft_ok_closes_formal` 仍是 false。
- `host_unavailable` 必须带 `probed_at`、`target`、`probe_result`。
- 没有 live 出处的 `not_reproduced` 拒绝，理由 `not_reproduced_requires_live_provenance`。live 上的未复现可以记下，但不能顺带发明 tok/s。
- live 捕获要同时有：`source=live`，新的 `run-w3-` run id（或 Eng 点名的 `run-` id），SoT 镜像，`host=windows_docker`，以及上面的上下文和政策。已发表的有限链目录名不能当作新 id。
- 镜像顺序：`docker.xuanyuan.run/lmsysorg/sglang:latest`，然后 `docker.xuanyuan.run/vllm/vllm-openai:latest`。优先 SGLang 家族。其它镜像拒绝。
- 两条轴都诚实时 `live_remeasure_recorded` 为 true。`outcome` 是 `unsupported_context_policy_mismatch`、`unsupported_context_same_policy`、`measured_larger_context_policy_mismatch` 或 `measured_larger_context_same_policy`。`acceptance` 仍是 `not_yet_accepted`，`formal_done` 仍是 false。它不把 2026-10-28 那一行验收掉，也不把 Formal W3-6 关掉。

`third_party/agentx-harness/`、`qa/` 和 `qa-artifacts/` 留在本机。捕获若要求推送它们，拒绝，理由 `local_only_tree`。`--formal` 也不往这些目录、`researchy/` 或 2026-10-28 的已发表报告里写结果。

dig HOLD。W3-7 停在一旁。不重开 W3-5。不做 homepage。软核心保持 tip 上的约 10963，不超过 11000，核心增量优先为 0。本模块在 `benchmarks/`，不增加 `perf_benchmark` 行。

## 复算

```bash
uv run python benchmarks/agentx_fullgraph_replay.py --formal
uv run pytest tests/performance/test_agentx_fullgraph_replay.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `agentx_fullgraph_context_live`。没有 live 捕获时 `outcome` 是 `live_contrast_not_executed`。`acceptance` 是 `not_yet_accepted`。`formal_done` 为 false。`live_remeasure_recorded` 为 false。`run_id` 为 null。`historical_graph.context_window` 为 32768，峰值仍是 149837 与 252709，`rewritten` 为 false。`historical_replay.official_success_cancel` 为 `4/1`，`ours_success_cancel` 为 `8/0`，`ranked` 为 false。`full_graph_passed` 为 false。`soft_ok_closes_formal` 为 false。`rs10_soft_ok_redone` 为 false。
