# GuideLLM prefetch 与 sweep rampup

对齐 GuideLLM GitHub main，**不是** PyPI `guidellm==0.8.1`（这两项在 0.8.1 尚未发布）：

| 能力 | 上游 | commit |
| --- | --- | --- |
| 请求图 prefetch | [GuideLLM #1280](https://github.com/vllm-project/guidellm/pull/1280) | `a50aefb994` |
| sweep constant 步继承 `rampup_duration` | [GuideLLM #1288](https://github.com/vllm-project/guidellm/pull/1288) | `e608371f68` |

#1287 的回归是：插值 constant 步的 `rampup_duration` 曾是 `0.0`，throughput 步却带有配置值。Poisson 步不接收该参数。

本页只描述负载准备和调度。不改 Observation，也不改 TTFT / ITL / TPOT / E2E 公式。

## prefetch

`single-turn-open-loop` 的 `settings.prefetch`，默认 `0`。这是本仓已有的开环速率路径。

| 值 | 行为 |
| --- | --- |
| `0` / `none` | 按身份返回数据集，不缓冲。测量时钟启动前没有额外读取。 |
| 正整数 N | 缓冲到 N 个 request node。一个 graph 跨过 N 时整图保留，不拆开。 |
| `all` / `-1` | 物化有限数据集的全部 graph。 |
| `start` | 只缓冲策略启动并发（`max_concurrency` 或闭环目标并发）。未设置并发上限时等于 `0`。 |

无限或循环数据集（合成源 `samples <= 0`，或 `on_exhausted: cycle` 且没有 `stop.session_count`）在 `prefetch=all` 时于**任何迭代之前**拒绝。同一数据集 `prefetch=start` 只拉取启动所需的 graph，不把迭代器走完。

一个 Session 是一张 graph，Turn 是 request node。连续且 `causal.graph_id` 相同的 Session 属于同一张 graph。

```yaml
pipeline:
  scheduler:
    plugin: single-turn-open-loop
    settings:
      request_rate: 5
      max_pending_requests: 64
      max_concurrency: 4
      prefetch: start          # 0 | N | all | -1 | start
      stop: {duration_s: 30}
      on_exhausted: cycle
```

`prefetch: all` 不能和上面的无限 cycle 一起用。有限 `stop.session_count`，或有限合成 `samples`，才可以 `all`。

## sweep.kind: guidellm

这不是 [sweep-slo.md](sweep-slo.md) 的 `axis` / `values` / `search`。序列为：

1. `synchronous`（闭环并发 1，无 rampup；前次完成后立即继续）
2. `throughput`（闭环补满并发；带 `rampup_duration` 的初始发放展开）
3. 在两者实测吞吐之间插值的 `constant` 或 `poisson` 步

`strategy_type: constant` 时，throughput 和每一档 constant 的 `rampup_duration` 都是配置的 D。`strategy_type: poisson` 时，插值步不接收 rampup，保持 `0`；Poisson 到达间隔仍是原来的指数间隔。已有 `arrival_ramp: {duration_s, end_multiplier}` 不变，且不会套到 Poisson 步上。

两个基线都不受基础 `request_rate` 限流，保存的 LoadProfile 没有目标 session/request rate。throughput 设置并发 C 和 rampup D 时，前 C 个请求的目标时刻为 `start + D × index / C`，第 C+1 个请求等待到 `start + D`；之后只受并发和公共资源限制，不再按速率增加间隔。未设置并发上限时不应用启动展开。

插值区间只消费正式 Trial 的 `overall/workload_rps.value`（`req/s`），其成功请求分子和包含响应完成的窗口由 Metrics 统一计算。不会把调度完成数或 offering 时间重新计算成成功吞吐。可用零值保留；两个基线都为零时中止。指标缺失、不可用、单位错误或数值非法时明确失败；取消的 Trial 不再启动后续扫描。所选 Metrics Plugin 必须在启动前声明该指标和 overall 窗口。

constant 步在 D 秒内把到达率从 0 线性升到目标速率（累计 `n = rate * t² / (2D)`），之后保持目标速率。这个坡道只在 `arrival_distribution` 为 constant 且没有 `arrival_ramp` 时生效。

```yaml
pipeline:
  scheduler:
    plugin: single-turn-open-loop
    settings:
      request_rate: 1          # 基线不使用此速率；插值步使用正式成功吞吐计算的速率
      max_pending_requests: 64
      max_concurrency: 8
      stop: {session_count: 20}
      on_exhausted: error
      sweep:
        kind: guidellm
        sweep_size: 5          # 含 synchronous 与 throughput，至少 2
        strategy_type: constant # constant | poisson
        rampup_duration: 10
```

`sweep_size: 5` 得到 1 个同步步、1 个吞吐步和 3 个插值步。Poisson 配置把第三项换成 Poisson，`rampup_duration` 仍写在 sweep 上，但不会进入 Poisson 步。
