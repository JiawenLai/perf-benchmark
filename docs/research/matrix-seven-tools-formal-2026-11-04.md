# MATRIX Formal：七工具重跑

日期：2026-11-04。基线 tip `93f7ba3904b10c25f80b48e621b896dd6d2427a4`（短 SHA `93f7ba39`，#132 Codex #116 residual Formal Done 之后的 Formal tip）。父提交 `539e12501305abcecd2ac2c7e6cd951412a90043`（短 SHA `539e1250`）。Joseph Formal stamp 谱系「盖章下一 Formal 切片」在 `53bb46cfdba903f90ce08f6c6e0b45db323a9a93`（短 SHA `53bb46cf`）指向这张 MATRIX Formal 重跑；那不是本卡的 tip。这是七工具 MATRIX 的 Formal 重测契约，不是 Soft-OK MATRIX 的重开，不是 W4-1 Formal（CLEAR=`competitor_random_shared`）的重做，也不是 Wave-3 Formal 残留、Wave-4、LR 或 Codex #116 的重开。

CLEAR 键是 `matrix_seven_tools_formal_live`。`clear_means` 是 `live Formal seven-tool MATRIX remasure with new run ids prefer run-matrix-… (host UP preferred); Soft-OK blocked_on_host is honesty only unless Eng accepts Formal Soft-OK after probed evidence`。`clear_does_not_mean` 是 `Soft-OK MATRIX alone; invent pass rates; rewrite 2026-10-28 tables; Soft-OK blocked_on_host / no_host_requested alone while Eng prefers live; redo W4-1 Formal as this card; dig unlock; homepage/weekly`。

五条不等价：

- CLEAR≠Soft-OK MATRIX reuse
- CLEAR≠invent-pass
- CLEAR≠null→0
- CLEAR≠no_host_requested-as-host-unavailable
- CLEAR≠W4-1 Formal redo

Soft-OK≠Formal。`formal_done` 保持 false。`formal_soft_ok` 保持 false。`eng_accepts_soft_ok_formal` 为 false。`soft_ok_closes_formal` 为 false。这次探活是诚实记录，不是 Formal Soft-OK，Eng 没有接受。Researchy CLEAR∥QA Mac 双绿和 Eng squash 都在这张草稿之后。HOLD squash。本锁不合并。dig HOLD。

锁在 Researchy 盒子里，不在这个仓库提交中：

- 锁：`researchy/ac-lock-2026-11-04-matrix-seven-tools-formal-live.md`
- 锁 sha256：`d006208197d9368d4bf77573c0b799170dcea5e8e81e075967956d00378ce07c`
- Notion：https://app.notion.com/p/40e91aaf20ca81098a88d57717c9667f
- 历史七工具表：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` 的「原始七工具结果」
- 汇总，只作历史：`benchmarks/real_serving_validation_2026_10_28/RESULTS.md`、`sglang_seven_tool_results.md`、`vllm_seven_tool_results.md`
- 既有适配器，本模块不调用：`benchmarks/cross_tool_runners/ours.py`、`vllm.py`、`evalscope_aisbench.py`、`guidellm_aiperf.py`，以及 `benchmarks/real_serving_validation_2026_10_28/sglang_native.py`、`compare.py`
- Wave-3 epic OUT，只作历史：「七工具 MATRIX 重跑需另盖章」。W3-4..7 的锁保持关闭。
- W4-1，只作历史：`researchy/ac-lock-2026-11-01-w4-1-competitor-random-shared.md`、`benchmarks/competitor_random_shared.py`、`docs/research/competitor-random-shared-2026-11-01.md`
- LR-1..3 与 Codex #116，只作历史：`researchy/ac-lock-2026-10-30-lr1-ttft-causal.md`、`researchy/ac-lock-2026-10-30-lr2-obs-overhead.md`、`researchy/ac-lock-2026-10-31-lr3-fail-cancel-itl.md`、`researchy/ac-lock-2026-11-04-codex116-obs-host-evidence-honest.md`
- Joseph/Codex Formal AC，只作历史：`researchy/formal-ac-2026-11-01-joseph-codex-no-host-requested.md`
- Soft-OK #124 只说明本地卫生：`third_party/agentx-harness/`、`/qa/`、`researchy/` 不推到 GitHub。那次清理不是这次 Formal 重测的证明。

2026-10-28 的七工具表不改。已发表的「原始七工具结果」留在原处，包括当时的 16/16、缺测破折号和「EOS 不等价」。那些数字不是这次 Formal 证明。本注不把它们写成通过率，也不把 `pass_rate=null` 写成 0 或通过。

## 缺口

Wave-3 把七工具 MATRIX 重跑留在 epic 之外，要另盖章。这张卡现在要的是另一件事：在 Windows Docker xuanyuan Formal 主机上，先 SGLang、后 vLLM，用新的 `run-matrix-` run id 重测七工具（perf-benchmark、vLLM bench、SGLang bench、EvalScope、AISBench、GuideLLM、AIPerf）。Eng 可以收窄成单引擎，或把未跑的工具标成 `not_in_scope` 并写明缺口。同条件键是模型、并发、EOS、输出上限和指标窗口，缺了就保持缺，不补成自然 EOS，也不补成通过。

## 这次环境的探活

记录机不是 Windows Docker。镜像顺序仍是先 `docker.xuanyuan.run/lmsysorg/sglang:latest`，然后 `docker.xuanyuan.run/vllm/vllm-openai:latest`。本机没有 docker inspect，`image_verified` 为 false。对历史 Formal 地址探活，没有启动七个工具，没有调用适配器，没有新建 run id。

```json
{
  "probed_at": "2026-11-04T03:56:41+00:00",
  "target": "http://100.113.93.11:30000/v1/models",
  "probe_result": "URLError: timed out"
}
```

`outcome` 是 `blocked_on_host`。`reason` 是 `host_unavailable`。这不是 `no_host_requested`。`pass_rate` 为 null。`pass_rate_null_is_zero` 与 `pass_rate_null_is_pass` 都是 false。`formal_done` 为 false。`formal_soft_ok` 为 false。`acceptance` 是 `not_yet_accepted`。null 不是 0，也不是七工具 Formal 通过。Eng 仍偏好 live 重测，所以这次探活不关闭 CLEAR。

## 契约

`benchmarks/matrix_seven_tools_formal.py` 默认对 `http://100.113.93.11:30000` 发 `GET /v1/models`。它不发压测，不启动 Observation，不启动七个适配器。`--no-probe` 才是未配置。

- 不给地址：`blocked_on_host` / `no_host_requested`。`probed` 为 false。`host_unavailable` 为空。这不是主机不可用，也不是 Formal Soft-OK。`no_host_requested_is_host_unavailable` 与 `no_host_requested_is_formal_soft_ok` 都是 false。
- 给了地址但连不上：`blocked_on_host` / `host_unavailable`。`host_unavailable` 必须同时有 `probed_at`、`target`、`probe_result`。缺任何一项，或 target 不是 http(s) URL，拒绝，理由 `host_unavailable_requires_probe`。
- HTTP 状态不是 200：`service_down`。探测字段留在 `service` 上，不改叫 `host_unavailable`。
- 模型端口返回 200、这次没有七工具捕获：`live_contrast_not_executed`。不把卡涂绿，不新建 run id，不启动适配器。
- 捕获把 `no_host_requested` 标成 `host_unavailable`：拒绝，理由 `no_host_requested_is_not_host_unavailable`。
- 捕获的来源是 MATRIX、`seven_tool`、`2026-10-28`：拒绝，理由 `soft_ok_matrix_is_not_this_formal`。
- 捕获的来源是 W4-1、`competitor_random_shared`：拒绝，理由 `w4_1_is_not_this_card`。Wave-3、其余 Wave-4、LR、Codex #116 同样拒绝。
- 非空的 `pass_rate`、`success_rate` 或 `canonical_rate`：拒绝，理由 `invented_pass_rate`。正文把 null 说成 0 或通过：拒绝，理由 `null_is_not_pass`。`pass_rate` 保持 null。
- `missing` 或 `not_in_scope` 若带上成功数 0 或指标 0：拒绝，理由 `null_metric_is_not_zero`。缺字段保持缺。`passed` 必须有非负整数成功/失败数，并且每个指标要么是数字，要么不能靠缺席冒充通过。
- 七个工具必须逐个出现。漏掉一个是 `tool_omitted`，不补成通过。Eng 子集用 `scoped_by=eng`，未跑的工具写 `not_in_scope` 和 `documented_as`。单引擎用 `engine_scope` 与 `scoped_by=eng`。默认顺序是 sglang 然后 vllm。
- 新的 id 用 `run-matrix-`。Eng 点名的 `run-` id 要 `eng_named: true`。已发表 run id、`run-w4-`、`run-w3-`、`run-cx116-` 拒绝。
- 测到的捕获必须是 `source=live`、`host=windows_docker`、镜像是上面两个 xuanyuan 仓库之一。`outcome` 可以是 `live_remeasure_recorded`。`formal_done` 仍是 false。本模块不把这次记录写成已执行：`matrix_executed` 与 `competitors_started` 保持 false。
- `formal_done: true` 或 `formal_soft_ok: true` 拒绝，理由 `formal_done_refused`。只写 Eng 接受、没有实测矩阵：拒绝，理由 `eng_accept_does_not_close_formal`。
- `not_reproduced` 要有 live 出处、新的 `run-matrix-` id、Windows Docker 和 xuanyuan 镜像。不补矩阵数字，不发明通过率。
- 要求改写 2026-10-28 表：拒绝，理由 `history_rewrite_refused`。

公式、单位和分母不在这张卡里改。软核心保持 tip 上的约 10963，不超过 11000，核心增量优先为 0。本模块在 `benchmarks/`，不增加 `perf_benchmark` 行。

dig HOLD。不做 homepage，不做 weekly，不重开 W4-1，不重开 Wave-3 / Wave-4 / LR / Codex #116。不把 Soft-OK MATRIX 重做成这张卡的产品证明。

## 复算

```bash
uv run python benchmarks/matrix_seven_tools_formal.py
uv run pytest tests/performance/test_matrix_seven_tools_formal.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `matrix_seven_tools_formal_live`。这次探活的 `reason` 是 `host_unavailable`，不是 `no_host_requested`。`pass_rate` 为 null。`formal_done` 为 false。`squash_hold` 为 true。没有新的 `run-matrix-` run id。
