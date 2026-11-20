# 场景配置：Observation + 一键 Mock

在仓库根目录执行以下命令。依赖由 `uv run --extra observation` 安装；需要 Python ≥3.11 和 rustup（仓库根目录固定 Rust 1.87.0）。
`run.py` 自动启动并最终关闭本次 mock 子进程，每次创建独立 SQLite 文件，不覆盖上次结果。
Mock 模式把 `tokenizer_path` 换成已提交的 `fixtures/tokenizer`。`--real` 保留 YAML 中的模型 tokenizer 路径。
安装检查使用 `bash scripts/smoke-first-run.sh`，它要求最后一行 JSON 的 `status` 为 `succeeded`。Docker 工作台只扫描 `/work/results`：`bash deploy/benchmark/deploy.sh smoke` 才会让 `http://127.0.0.1:8088/#/runs` 列出这次 Run；默认输出目录 `examples/scenarios/debug/` 不会出现在页面上。同一工作台的 `/benchmarks` 可以选择 Perf 或 Eval。Compose 下 `EVAL_BENCHMARK_PUBLIC_URL` 默认为 `http://127.0.0.1:5001/`，`EVAL_BENCHMARK_INTERNAL_URL` 默认为 `http://eval-benchmark:5000/`。本机 `scripts/start-workbench.sh` 默认通过 `http://127.0.0.1:5001/` 连接 Eval。
默认监听 mock `127.0.0.1:18080`、Observer `0.0.0.0` 的动态端口，请逐个运行。

| 场景 | 配置 / 命令中的名称 | 默认负载 |
|---|---|---|
| 单轮 OpenQA 并发扫描 + SLO | `01-sweep-single-openqa` | C=1/2/4/8/16；每档 100 个 Session；逐点检查 SLO |
| 单轮 LongBench v1 并发扫描 + SLO | `02-sweep-single-longbench` | C=1/2/4/8/16；每档 100 个 Session；逐点检查 SLO |
| 多轮 ShareGPT 并发扫描 + SLO | `03-sweep-multiturn-sharegpt` | HTTP C=1/2/4/8/16；最多 16 个活跃 Session；每档检查 SLO |
| 单轮 OpenQA 开环 | `04-open-loop-single-openqa` | 5 requests/s；60 秒 |
| 多轮 ShareGPT 开环 | `05-open-loop-multiturn-sharegpt` | 2 sessions/s、8 requests/s；60 秒 |
| 多轮 SWE 固定并发 | `06-fixed-multiturn-swe-20min` | HTTP C=16，活跃 Session 上限 16；1,200 秒 |
| 7 天短连接 | `07-soak-7day-short` | OpenQA 单轮 C=16；604,800 秒；request 连接池范围 |
| 7 天长连接 | `08-soak-7day-long` | OpenQA 单轮 C=16；604,800 秒；trial 连接池范围 |
| 单轮 OpenQA 自适应 SLO 搜索 | `09-slo-search-single-openqa` | C 范围 1–16；初始 1；精度 1；最多 20 个 Trial |
| 单轮 LongBench v1 自适应 SLO 搜索 | `10-slo-search-single-longbench` | C 范围 1–16；初始 1；精度 1；最多 20 个 Trial |
| 多轮 ShareGPT 自适应 SLO 搜索 | `11-slo-search-multiturn-sharegpt` | C 范围 1–16；活跃 Session 上限 16；最多 20 个 Trial |
| 固定档位 Pareto | `12-sweep-values-pareto` | C=1/2/4；`gpu_count: 2`；固定 nextn=1、acceptance_rate=1；HTML `#pareto` |

开环示例不设并发上限，由到达时钟驱动，pending 队列上限均为 256；队列溢出会按现有契约使 Run 失败。
多轮的 Session 与 Request 是独立时钟，后续 Turn 必须等待前一轮结束；配置速率不保证等于实测速率。
当前两轮 ShareGPT 样例在 2 sessions/s 下每秒仅提供约 4 个新 Turn，8 requests/s 时钟可能受需求限制。

## 一键执行

以下每一行都能独立启动 mock 并运行对应 YAML；最后两行会实际持续运行 7 天。

```bash
uv run --extra observation python examples/scenarios/run.py 01-sweep-single-openqa
uv run --extra observation python examples/scenarios/run.py 02-sweep-single-longbench
uv run --extra observation python examples/scenarios/run.py 03-sweep-multiturn-sharegpt
uv run --extra observation python examples/scenarios/run.py 04-open-loop-single-openqa
uv run --extra observation python examples/scenarios/run.py 05-open-loop-multiturn-sharegpt
uv run --extra observation python examples/scenarios/run.py 06-fixed-multiturn-swe-20min
uv run --extra observation python examples/scenarios/run.py 07-soak-7day-short --fail-every 17
uv run --extra observation python examples/scenarios/run.py 08-soak-7day-long --fail-every 17
```

新增的三份自适应 SLO 搜索配置也使用同一入口，全部开启 Observation：

```bash
uv run --extra observation python examples/scenarios/run.py 09-slo-search-single-openqa
uv run --extra observation python examples/scenarios/run.py 10-slo-search-single-longbench
uv run --extra observation python examples/scenarios/run.py 11-slo-search-multiturn-sharegpt
uv run --extra observation python examples/scenarios/run.py 12-sweep-values-pareto
```

快速检查任意场景时追加 `--smoke`：扫描每档执行 8 个 Session，其他场景运行 3 秒。
只有 SWE 的 smoke 会替换为三轮合成格式样例，避免准备完整 2 GB 数据；正式命令使用用户提供的 SWE 目录。
这些是发压时长，不包含加载、tokenizer、收尾和观察进程最终追赶时间。

```bash
uv run --extra observation python examples/scenarios/run.py 08-soak-7day-long --smoke --fail-every 3
```

Mock 每次流式响应发送 12 个输出事件，事件间隔 20 ms。`--fail-every N` 每 N 次请求返回一次 503，用于验证失败重试。
usage 为固定虚构值；Mock 结果只用于功能检查，不能作为真实 token 测量或客户端性能验收证据。

## 固定并发点检查 SLO 与自适应搜索

原来三份扫描配置（01–03）现在默认带 SLO。保留 `[1, 2, 4, 8, 16]` 时这样配置：

```yaml
sweep:
  axis: max_concurrency
  values: [1, 2, 4, 8, 16]
  slo:
    window: overall
    min_samples: 5
    rules:
      - {metric: ttft, statistic: p99, op: le, value: 1s}
      - {metric: tpot, statistic: am, op: le, value: 50ms}
      - {metric: e2e, statistic: p99, op: le, value: 5s}
      - {metric: success_rate, statistic: value, op: ge, value: 0.99}
```

每个并发点检查上述四项，全部达标才算通过；固定点模式跑完全部档位，某档 SLO 失败不会提前停止。
报告给出每条规则的实测值和 pass/fail/indeterminate，以及给定档位中最大的通过值 `passing`。
这只能说明“已列出的点里哪个最高且达标”，不推断未测的 C=3/5/6/7 等点；不会自动插入测试点。
Console / HTML 另有两行：**峰值吞吐点**是本次已测负载有效点的最大完成 rps（GuideLLM Req，成功完成数 / 窗口）；**SLO 达标点**是仍通过 SLO 的最高负载。到达 rps（开环 `constant@x`）与完成 rps 分列。09–11 是闭环并发搜索，没有到达目标，到达列不适用，两行的完成 rps 仍然分开。短扫描或 ramp 可能低估峰值。
固定点扫描终态 `completed`、Run `succeeded` 或退出码 0 不等于 SLO 全部通过，需查看 SLO 证据表。

09–11 搜索同时满足 TTFT P90 ≤ 10 秒、平均 TPOT ≤ 30 毫秒的最高并发。三个模板的 `sweep` 均使用以下设置。

```yaml
search:
  min: 1
  max: 16
  initial: 1
  resolution: 1
  max_trials: 20
  timeout_s: 14400
validity:
  min_duration_s: 30
  max_scheduler_lag_ms: 20
  load_tolerance_ratio: 0.1
slo:
  window: overall
  min_samples: 100
  rules:
    - {metric: ttft, statistic: p90, op: le, value: 10s}
    - {metric: tpot, statistic: am, op: le, value: 30ms}
```

`values` 与 `search` **互斥**，不能同时写。自适应模式从 1 开始，通过时倍增到 2/4/8/16；
遇到失败后缩小通过/失败区间，可测试 3、6、7 等中间并发，并在达到精度后复测两端。
它假设低并发通过、高并发失败；若负载不满足该假设，使用固定点模式完整查看各点。
`boundary_confirmed` 表示边界复测通过；`upper_limit_passed` 表示配置上限仍达标，不能声称找到真实容量上限。
09–11 每档默认执行 128 个会话，数据集用尽后循环。每次探测和确认均要求发压窗口内至少有 100 个请求启动，
各分布指标也须达到 100 个有效样本。窗口截止后的请求不能补足发压样本。网页调整搜索范围时，每档会话数至少为
100 加最高并发；多轮场景按最高并发和活跃会话上限中较大的值预留。实际样本数、时长、调度滞后和并发偏差均以 Trial 实测为准。
负载有效性不足时结果为 `indeterminate`。较快的 mock 也可能达不到 30 秒发压时长。
`--smoke` 仅检查运行流程，会把扫描缩为每档 8 个会话；需要容量结论时使用完整模板。
每点如配置多次 `repetitions`，必须每次都达标，不平均 P99 或挑最好一次。
完整参数解释见 [配置说明](../config-reference.yaml)，搜索算法和终态见 [Sweep 与 SLO](../../docs/sweep-slo.md)。

## 数据与多轮含义

- OpenQA：`../../../open_qa.jsonl`，即用户提供的仓库上一级文件。
- SWE：`../../../swe_bench_openai_new_matched_v6`，完整目录；`openai-messages` 开启 `multi_turn`。
  按 `token_name` 分组、按 `created` 排序，每条记录携带完整历史快照；不会执行代码、调用工具或运行 SWE 评测器。
  本地数据共 9,600 条 / 575 个 Session，轮数 1–109，包含 11 个单轮 Session。
- ShareGPT：复用 `../data/sharegpt.jsonl`，仅一条两轮格式样例。正式压测请替换 `loader.settings.data_files` 为完整数据路径。
  `live_continuation: false` 回放记录中的助手答案，使后续输入可复现；改为 `true` 才使用本次模型实测回答延续会话。
- LongBench：用户确认的适配器为 `longbench_v1`。`data/longbench_v1.jsonl` 是合成代码文本格式样例，**不是官方 LongBench 数据集**。
  正式压测需要提供含 `question` 字段的数据；原始 `context/input` 格式不能直接传给这个适配器。
- 全部使用 `selector: all` 保留完整 Session，避免 token 筛选或 limit 把长会话裁断。多轮内逐轮串行，不限制恰好两轮。
- tokenizer：Mock 使用已提交的 `fixtures/tokenizer`。YAML 与 `--real` 仍指向仓内 `qwen3-5`；接入真实模型时改为与目标模型匹配的目录。
- `on_exhausted: cycle` 重放数据直至满足 Session 数或时长。默认 `cache_isolation: none`，同一输入可能命中服务端前缀缓存。
  要隔离循环缓存时可选择 `salt` 或 `first_turn_prefix`，每个 Trial/cycle 使用独立作用域；前者要求后端支持 `cache_salt`，后者会修改输入文本。

## Observation 与真实服务

所有 YAML 顶层都有 `observation.enabled: true`。默认一键 mock 模式将 OTLP 指向 mock 的接收端，仅确认导出请求被接收，
不保存 Trace，也不会自动部署 Grafana。实时指标可在运行期间查看：

```bash
curl http://127.0.0.1:<启动日志中的Observer端口>/metrics
```

需要 Grafana/Tempo 历史查询时，复用已有 [Observation 平台](../observation/README.md)：

```bash
docker compose -f deploy/observation/compose.yaml up -d
uv run --extra observation python examples/scenarios/run.py 01-sweep-single-openqa --stack
```

Grafana：<http://127.0.0.1:3000>；`--stack` 保留 YAML 的 Alloy OTLP 地址。
示例平台 Prometheus 默认只保留 24 小时，若要查询完整 7 天历史，请在启动前将平台 retention 调整到至少 7 天并配置相应磁盘容量。
SQLite 始终是每次 Run 的权威结果，Trace 默认采样 1%，请求事实全量保存。

接真实服务时修改 YAML 的 `pipeline.executor.settings.base_url`、`model`、tokenizer 和数据路径，再运行：

```bash
uv run --extra observation python examples/scenarios/run.py 06-fixed-multiturn-swe-20min --real
```

`--real` 不启动 mock、不覆盖服务 URL 或 OTLP 地址。API key 使用现有 `PERF_TARGET_API_KEY` 环境变量。
YAML 也可以直接交给正式 CLI：`uv run --extra observation perf-benchmark run examples/scenarios/<名称>.yaml`；
此时服务须已启动，结果使用 YAML 中的固定路径。相对路径始终相对于 YAML 所在目录。

## Retry、Cancel、连接与停止

两份 7 天 YAML 的配置可直接修改：

```yaml
retry:
  model: constant
  on_status: [failed]
  probability: 1.0
  max_attempts: 3
  delay_s: 0.5
cancel:
  model: constant
  probability: 0.1
  after_outputs: {min: 3, max: 8}
```

`max_attempts` 包含首次请求；只重试安全可恢复的失败，不重试取消。将 `retry.probability` 或 `cancel.probability` 设为 0 可分别关闭。
取消概率逐 Attempt 抽样，实际取消率可能更低；输出事件不等同于 token。也可将 `after_outputs` 替换为 `after_first_output_ms: 200`。
需要成功后重发时，把 `on_status` 改成 `[succeeded, failed]`。多轮取消后继续下一轮可设置 Scheduler 的 `continue_on_cancel: true`；默认 false。

短连接 `connection_scope: request` 每 Attempt 新建连接，重试也重建；长连接 `trial` 在整个 Trial 共享连接池。
`session` 只在一个 Session 的轮次与重试间复用。长连接表示可复用，不保证同一 TCP 连接保持七天；服务端关闭后会重建。

当前领域状态聚合会保留取消结果：到时停止时，未完成会话可能以 `duration_elapsed` 结束，最终 Run 可能是 `cancelled`、退出码为 1。
概率取消也可能产生这个最终状态；不会因此立刻停止当前 Trial 发压，实际停止依据仍是配置时长。
注入 503 后若最终 Attempt 仍失败，Run 可以是 `failed`，退出码同样为 1；以 Attempt 序号检查重试是否执行。
请结合 SQLite 中 Trial 的 `termination_reason` 和请求事实区分到时停止、策略取消、外部中断与故障。
扫描使用 Session 数停止，以免某档到时取消令现有 sweep 提前收尾。没有把实际取消或失败改写成成功。

运行中按 Ctrl-C 可提前结束，已提交结果保留。7 天配置不会自动重启或跨进程断点续跑。

## 初始 8 场景验证（2026-09-07）

- 8 份 YAML 均通过 Stage 配置和 Observation 设置解析，引用的本地路径存在。
- 8 个场景完成缩短版 mock 执行；三组 sweep 均完成五档。修复后复验定时场景，观察进程正常完成，无 warning。
- 完整读取各结果库的增量记录，所有已执行 Attempt 均保存 Trace Context；扫描以 `session_count_reached`、定时场景以 `duration_elapsed` 结束。
- 503 注入验证了两种连接配置下的重试与概率取消；另用真实 SWE 的一个两轮会话验证 Loader → Normalization → Go HTTP → SQLite → Observer。
- 修正了两项阻塞：多轮 Scheduler 原先只接受恰好两轮；非 sweep Trial 的空比较值导致增量 Reader JSON 解码失败。两项均有先失败、修复后通过的行为测试。
- `uv lock --check`、Ruff、`git diff --check` 通过；`uv run --extra observation pytest`：748 passed、13 skipped，无 warning。核心规模 8,999 行，通过 9,000 行门槛。
- 未执行完整 20 分钟 / 7 天、全量 SWE 发压、真实模型服务、真实 Grafana/Tempo 平台或性能验收；以上 mock 结果不代表这些验证通过。

## SLO 补充验证（2026-09-07）

- 配置总数增至 11 份，均通过 Stage 参数、SLO 指标/单位与 Observation 校验；一键入口自动列出新增文件。
- 01–03 的固定点 SLO mock smoke 均完成 5 个 Trial、20 条规则检查，最终 `completed`、`passing=16`。
- 09–11 的自适应搜索 mock smoke 均完成 6 个 Trial、24 条规则检查，包括 C=16 的确认复测，最终 `upper_limit_passed`。
- 逐库使用 ResultReader 验证了实际探测点、复测点、规则证据和终态；6 次运行均无 warning，Observation 正常完成。
- `uv lock --check`、Ruff、`git diff --check` 通过；完整测试 748 passed、13 skipped，无 warning。
- 本轮只增加/修改示例与说明，不修改 Scheduler 算法。真实容量边界仍需真实服务和足够样本验证，不能从 mock 推断。
