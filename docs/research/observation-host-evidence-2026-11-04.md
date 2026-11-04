# Observation 开/关：主机证据要诚实

日期：2026-11-04。基线 tip `539e12501305abcecd2ac2c7e6cd951412a90043`（短 SHA `539e1250`，#131 Soft-OK 之后的 Formal 契约 tip）。Joseph Formal stamp base 是 `53bb46cfdba903f90ce08f6c6e0b45db323a9a93`（短 SHA `53bb46cf`，#130 W3-7 Formal squash 之后的 master）。这是 Codex #116 的 Formal 残留：Observation 开/关开销的主机证据诚实。它不是 LR-2 / #116 Soft-OK 的重开，不是 RS-9 Soft-OK / #107 的重做，也不是 W4-3 Formal（CLEAR=`obs_on_off_remeasure`）的重做。

CLEAR 键是 `obs_host_evidence_honest`。`clear_means` 是 `live Formal host evidence for Obs on/off overhead honesty with new run ids prefer run-cx116-… (host UP preferred); Soft-OK blocked_on_host is honesty only unless Eng accepts Formal Soft-OK after probed evidence`。`clear_does_not_mean` 是 `reuse LR-2/#116 Soft-OK blocked_on_host / no_host_requested alone; no_host_requested as host-unavailable; overhead=null as zero/pass; redo W4-3 obs_on_off_remeasure as this card; dig unlock; MATRIX Formal reopen; homepage/weekly`。

四条不等价：

- CLEAR≠LR-2 Soft-OK reuse
- CLEAR≠no_host_requested-as-host-unavailable
- CLEAR≠null-as-zero
- CLEAR≠W4-3 Formal redo

Soft-OK≠Formal。`formal_done` 保持 false。`formal_soft_ok` 保持 false。`eng_accepts_soft_ok_formal` 为 false。`soft_ok_closes_formal` 为 false。Researchy CLEAR∥QA Mac 双绿和 Eng squash 都在这张草稿之后。HOLD squash。本锁不合并。dig HOLD。

锁在 Researchy 盒子里，不在这个仓库提交中：

- 锁：`researchy/ac-lock-2026-11-04-codex116-obs-host-evidence-honest.md`
- 锁 sha256：`107f3a28d1b54c7b83034bc7aa88847d912afda121f5ea9c5759a5691e2b8a69`
- Notion：https://app.notion.com/p/40e91aaf20ca81799fbde64c7ab9e536
- 对照表未解决行：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md` 的「Observation 深度与开销」
- 汇总：`benchmarks/real_serving_validation_2026_10_28/RESULTS.md`
- RS-9 标签，只作历史：`benchmarks/observation_dcp_overhead.py`、`tests/performance/test_observation_dcp_overhead.py`、`docs/research/observation-dcp-overhead-2026-10-29.md`、`researchy/ac-lock-2026-10-29-rs9-observation-dcp-overhead.md`
- LR-2 / #116，只作历史：`researchy/ac-lock-2026-10-30-lr2-obs-overhead.md`、`researchy/clear-2026-10-31-pr116-lr2-obs-overhead.md`、`benchmarks/observation_live_overhead.py`、`docs/research/observation-live-overhead-2026-10-30.md`
- W4-3，只作历史：`researchy/ac-lock-2026-11-01-w4-3-obs-on-off-remeasure.md`、`benchmarks/observation_on_off_remeasure.py`、`docs/research/observation-on-off-remeasure-2026-11-01.md`
- Joseph/Codex Formal AC，只作历史：`researchy/formal-ac-2026-11-01-joseph-codex-no-host-requested.md`
- Soft-OK #124 只说明本地卫生：`third_party/agentx-harness/`、`/qa/`、`researchy/` 不推到 GitHub。那次清理不是这次 Formal 重测的证明。

2026-10-28 的表不改。已发表的那一行仍是：两引擎各 45 秒真实监控可用；WSL DCGM 基础 GPU 三字段通过，DCP profiling 不支持。还缺支持 profiling 的环境，以及监控开/关同条件性能对照。历史 Soft-OK、`blocked_on_host`、`no_host_requested` 和已发表 run id 留在原处。本注不把它们写成这次 Formal 证明，也不把 `overhead=null` 写成 0 或监控开销通过。

## 缺口

LR-2 / #116 的 Soft-OK 停在 `blocked_on_host`。没给主机地址时的理由是 `no_host_requested`。那不是探活失败，也不是主机不可用。W4-3 已经有 metrics 开着的开/关重测契约，CLEAR 是 `obs_on_off_remeasure`，那张卡保持关闭。这张卡要的是另一件事：在 Windows Docker xuanyuan Formal 主机上，要么给出带单位的开销数字和新的 `run-cx116-` run id，要么在真正探过之后留下可审计的残留。探活失败必须在 `host_unavailable` 下同时写下时间、目标 URL 和探测结果。

## 这次环境的探活

记录机不是 Windows Docker。镜像顺序仍是先 `docker.xuanyuan.run/lmsysorg/sglang:latest`，然后 `docker.xuanyuan.run/vllm/vllm-openai:latest`。本机没有 docker inspect，`image_verified` 为 false。对历史 Formal 地址探活，没有启动 Observation，没有新建 run id。

```json
{
  "probed_at": "2026-11-04T03:11:17+00:00",
  "target": "http://100.113.93.11:30000/v1/models",
  "probe_result": "URLError: timed out"
}
```

`outcome` 是 `blocked_on_host`。`reason` 是 `host_unavailable`。这不是 `no_host_requested`。`overhead` 为 null。`overhead_null_is_zero`、`overhead_null_is_pass`、`overhead_null_is_monitoring_pass` 都是 false。`formal_done` 为 false。`formal_soft_ok` 为 false。`acceptance` 是 `not_yet_accepted`。null 不是 0，也不是监控开销 Formal 通过。

## 契约

`benchmarks/observation_host_evidence.py` 默认对 `http://100.113.93.11:30000` 发 `GET /v1/models`。它不发压测，不启动 Observation。`--no-probe` 才是未配置。

- 不给地址：`blocked_on_host` / `no_host_requested`。`probed` 为 false。`host_unavailable` 为空。这不是主机不可用，也不是 Formal Soft-OK。`no_host_requested_is_host_unavailable` 与 `no_host_requested_is_formal_soft_ok` 都是 false。
- 给了地址但连不上：`blocked_on_host` / `host_unavailable`。`host_unavailable` 必须同时有 `probed_at`、`target`、`probe_result`。缺任何一项，或 target 不是 http(s) URL，拒绝，理由 `host_unavailable_requires_probe`，不把它涂成探活失败。
- HTTP 状态不是 200：`service_down`。探测字段留在 `service` 上，不改叫 `host_unavailable`。
- 模型端口返回 200、这次没有开/关一对：`live_contrast_not_executed`。不把卡涂绿，不新建 run id，不启动 Observation。
- `overhead` 为 null，同时声称零开销、通过、或监控开销 Formal 通过：拒绝，理由 `null_overhead_is_not_zero`。数字保持 null，三面旗标保持 false。
- 捕获把 `no_host_requested` 标成 `host_unavailable`：拒绝，理由 `no_host_requested_is_not_host_unavailable`。
- 捕获的来源是 LR-2、`#116`、`pr116`、`blocked_on_host`、`no_host_requested`：拒绝。这些不是这张卡的 Formal 证明。
- 捕获的来源是 RS-9、`#107`、`dcp_capability_and_overhead`：拒绝，理由 `rs9_soft_ok_is_not_this_card`。
- 捕获的来源是 W4-3、`obs_on_off_remeasure`：拒绝，理由 `w4_3_is_not_this_card`。
- 已发表 `run-2809493ebe78`、`run-c640b25b6c5d` 拒绝，理由 `published_run_is_not_this_formal`。`run-w4-` 拒绝，理由 `w4_3_run_is_not_this_card`。新的 id 用 `run-cx116-`，或 Eng 点名的 `run-` id（`eng_named: true`）。
- 测到的一对必须是 `source=live`、`host=windows_docker`、镜像是上面两个 xuanyuan 仓库之一。开销是开减关，单位来自 `metric` 的 `_s` / `_ms`，或与之相同的显式 `unit`。报告写出 `overhead`、`overhead_unit` 和 `overhead_with_unit`。`formal_done` 仍是 false。差恰好为 `0` 时记下 `0`，`zero_overhead` 仍是 false，不把它当成监控开销通过。
- `formal_done: true` 拒绝，理由 `formal_done_refused`。只写 Eng 接受、没有实测一对：拒绝，理由 `eng_accept_does_not_close_formal`。
- `not_reproduced` 要有 live 出处、新的 `run-cx116-` id、Windows Docker 和 xuanyuan 镜像。不补开销数字。

公式、单位定义和分母不在这张卡里改。软核心保持 tip 上的约 10963，不超过 11000，核心增量优先为 0。本模块在 `benchmarks/`，不增加 `perf_benchmark` 行。

dig HOLD。不做 homepage，不做 weekly，不做 MATRIX Formal 重跑，不重开 Wave-3，不把 W4-3 或 RS-9 重做成这张卡的产品证明。

## 复算

```bash
uv run python benchmarks/observation_host_evidence.py
uv run pytest tests/performance/test_observation_host_evidence.py tests/performance/test_observation_dcp_overhead.py tests/core/test_code_size.py -q
uv lock --check
```

报告里的 `clear` 是 `obs_host_evidence_honest`。这次探活的 `reason` 是 `host_unavailable`，不是 `no_host_requested`。`overhead` 为 null。`formal_done` 为 false。`squash_hold` 为 true。
