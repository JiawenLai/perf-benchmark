# 稳态压力与统计窗口

本文是闭环稳态发压和全窗口 / 稳态窗口的口径说明，供配置、读报告和后续 QA 使用。TTFT、TPOT、ITL、E2E 的单位和分母仍与 `standard-window-v8` 相同。measurement contract 现为 `standard-window-v11`：v9 增加了 Effective/Active 时间加权吞吐，v10 把输出事件收成共用组件掩码，v11 增加 Session 到达时钟最大滞后资格证据；Request 指标沿用 v10。

可运行配置：[`examples/steady-plateau.yaml`](../examples/steady-plateau.yaml)。

## 两个窗口

| 窗口 | 含义 | 报告里的位置 |
| --- | --- | --- |
| `overall` | 全窗口。Trial 内已记录事实的完整时间边界 | Console「Full window」列；HTML「全窗口 overall」 |
| `steady_occupancy` | 稳态窗口。in-flight 达到阈值的最长连续时段 | Console「Steady window」列；HTML「稳态窗口 steady_occupancy」 |

另外三个既有窗口保持不变：`last30s`、`drop_first_20pct`、`steady_strip_10pct`（稳态段再去掉首尾各 10%）。
窗口不可用时保留 `unavailable_reason`，不写成 0。常见原因：

- `target_not_reached`：占用没有达到阈值
- `steady_too_short`：连续段短于 `metrics.steady.min_duration_s`（默认 1 秒）
- `unbounded_by_scheduler`：没有 `target_concurrency`（开环未设目标并发）
- `measurement_window_unavailable`：没有可用的测量起止

阈值是 `ceil(min_ratio × target_concurrency)`。统计窗口的 `min_ratio` 来自
`metrics.steady.min_ratio`，默认 **0.95**。plateau 的 `min_ratio` 只决定何时开始 pressure 计时，
默认也是 **0.95**。两个旋钮仍然分开，改一边不会改另一边。省略时两边都是 0.95，与 Researchy 的
default 0.95 对齐。可运行示例把两边都显式写成 0.95，数值与默认相同。

`min_duration_s` 始终来自 `metrics.steady`，只决定多长的连续段才算稳态窗口，不决定发压多久。

## 可选 plateau 发压

只加在有 `target_concurrency` 的闭环 Scheduler 上（`turn-closed-loop`、`session-closed-loop`）。
省略整个 `plateau` 时，发压与原来相同。稳态窗口仍用 `metrics.steady.min_ratio`，默认 0.95。

```yaml
scheduler:
  plugin: turn-closed-loop
  settings:
    max_concurrency: 8
    stop: {duration_s: 120}     # 从 Trial 起点算的硬上限，可省略
    on_exhausted: cycle         # 小数据集要撑住 pressure_s 时需要循环
    plateau:
      min_ratio: 0.95           # 默认 0.95；(0, 1]
      pressure_s: 15            # 默认 15；秒，闭区间 [1, 86400]
```

行为：

1. 发压方式仍是原来的闭环并发，不另建到达过程。
2. in-flight 第一次 `>= ceil(min_ratio × target_concurrency)` 时开始 pressure 计时。
3. 计时不因占用短暂下降而重置。期间继续按原并发发新请求。
4. `pressure_s` 到达后停止发新请求，已发出的请求照常收尾。`termination_reason` 为 `plateau_pressure_elapsed`。
5. `stop.duration_s` 或 `stop.session_count` 仍可用。硬上限更早触发时原因仍是 `duration_elapsed` 或 `session_count_reached`。
6. 数据集先耗尽且没有 cycle 时，原因是 `source_exhausted`，即使还没撑满 pressure。
7. 开环没有 `target_concurrency`。即使写了 `max_concurrency`，配置 plateau 也会在 Trial 开始时失败。

in-flight 取自公共 admission gate 的已准入减已完成，不读取 Metrics collector 或 ExecutionEngine 内部状态。

## 样本建议

目标并发为 C 时，建议本次发压至少覆盖 **5 × C** 个已开始请求（SGLang 一类基准常用的样本规模）。
这个数写入 Trial diagnostics 的 `recommended_min_samples` 和 `sample_guidance=prefer_at_least_5x_concurrency`。
它不进入 SLO，也不把小 fixture 判失败。有效性若需要硬门槛，仍用已有 `validity.min_samples`。

## 和参照工具的差别

这些差别是故意的，QA 不要把数值差直接当成公式错误。

| 参照 | 他们怎么做 | 本仓库 |
| --- | --- | --- |
| AIPerf Active | 同一条阶段阶梯函数，分母只保留 phase concurrency > 0 的区间 | `active_prefill_throughput`、`active_decode_throughput`、`active_total_throughput`。不是 `steady_occupancy` |
| AIPerf Effective | Σ(v_i Δt_i) / (window_end − window_start)，空闲留在分母里 | `effective_*_throughput`。容量规划用它，阶段峰值用 Active。不是把 `overall` 改名 |
| AIPerf effective_latency | `end_ns - credit_issued_ns` | `effective_latency = response_completed_ns - offered_ns`。`e2e` 仍是 `response_completed_ns - request_ns`。不把这段等待加进 TTFT |
| AISBench `--pressure` + `--pressure-time` | 压测模式默认约 15 秒，范围 [1, 86400]；稳定段按达到最大并发的请求起点重算 | `pressure_s` 用同一默认和范围，但是 YAML，没有第二条 CLI。计时从第一次越过阈值开始，而不是把整段墙钟都叫做 pressure |
| AISBench stable stage | 稳定段通常要求并发达到配置的最大并发 | 统计窗口和 plateau 发压默认都是 0.95，都用 `ceil`。并发 10 时阈值是 10。示例把两边写成 0.95，与默认相同 |
| AISBench 吞吐置信 | 建议最大 E2EL 小于阶段时长的 1/3 | 未自动套用该规则。窗口时长和 E2E 都在报告里，QA 可以自行核对 |
| GuideLLM warmup/cooldown | 按请求百分比切 warmup、active、cooldown | 不新增百分比阶段。预热请求仍走 `application.preparation.warmup_requests`，不进入正式结果 |
| `stop.duration_s` | — | 保持「从 Trial 起点算的总发压时长」，包含爬坡。7 天压测仍可写 604800，不受 plateau 的 86400 上限约束 |

## QA 检查

不改 Observation、前端工作台或 Codex observation UI。下面这些足够核对本次口径。

1. 不写 `plateau` 的现有闭环配置仍能跑完。未写 `metrics.steady.min_ratio` 时，稳态阈值按默认 0.95。显式写成 0.9 的配置仍按 0.9。
2. `examples/steady-plateau.yaml`：先 `uv run python examples/scenarios/mock_server.py`，再
   `uv run perf-benchmark run examples/steady-plateau.yaml`。Mock 很快，15 秒 pressure 内会循环
   两行样例数据。结束后看 Console 的 Full vs steady，以及 HTML 的「全窗口与稳态窗口」。
3. 成功的 plateau Trial：`termination_reason` 为 `plateau_pressure_elapsed`，除非 120 秒硬上限或数据集先结束。
4. 省略 `metrics.steady.min_ratio` 时，`steady_occupancy` 可用的阈值是 `ceil(0.95 × target_concurrency)`。`examples/steady-plateau.yaml` 把该字段显式写成 0.95，与默认相同。不可用时原因是上面列出的之一。
5. 并发 C 的 diagnostics 含 `recommended_min_samples = 5C`。样本更少时 Run 仍可成功。
6. `plateau.pressure_s` 写出 0.5 或 86401，或开环配置 plateau，启动即失败。
7. 全窗口和稳态窗口的 TTFT/TPOT 单位和分母仍与 `standard-window-v8` 相同，契约版本是 `standard-window-v11`。非流式的 TTFT/TPOT/ITL 仍是 `non_streaming_response`。Effective/Active 是每个窗口内部的两个分母，不要把它读成 overall 对 steady。

自动化覆盖在 `tests/scheduler/test_plateau.py`、`tests/metrics/test_standard.py` 的 plateau 阈值用例，
以及 Console/HTML 导出测试里的双窗口文案。Observation 测试不在本次必跑范围内。
