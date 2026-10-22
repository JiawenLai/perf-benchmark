# GuideLLM prefetch 与统一 load

请求图 prefetch 参考 GuideLLM `a50aefb994`。调度使用本仓共享的 load，不提供另一套升压参数。

## prefetch

`turn-open-loop` 的 `settings.prefetch`，默认 `0`。这是本仓已有的开环速率路径。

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
    plugin: turn-open-loop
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

序列保持 synchronous → throughput → 插值 constant/Poisson。两条基线不受基础 request_rate 限流，使用闭环策略；每一步均保留本次冻结 load。throughput 按公共并发 gate 真正爬坡，不只慢慢发前几个请求。constant 与 Poisson 插值步共享同一积分速率曲线。

```yaml
pipeline:
  scheduler:
    plugin: turn-open-loop
    settings:
      request_rate: 1
      max_pending_requests: 256
      max_concurrency: 8
      load:
        ramp_up_s: 5
        hold_s: 30
      on_exhausted: cycle
      sweep:
        kind: guidellm
        sweep_size: 5
        strategy_type: constant
```

每个 Trial 单独运行 5 秒爬坡与 30 秒保持，再排空。load 也支持 strategy_type: poisson。
没有 load 时，可以用有限 stop.session_count 或 stop.duration_s 表达固定运行。

插值仅消费正式预选窗口的 workload_rps.value（req/s）；配置 load 时是 hold，否则是 overall。缺失、不可用、非法单位/数值时失败，不从调度计数重算。可用零保留；两个基线都为零时停止。真正取消不再启动下一步；正常 load 截止产生的部分会话状态与工具执行状态分开读取。

prefetch=all 拒绝无限 cycle，即使 load 的运行时间有限；时间有限不代表输入迭代器有限。start 仍只缓冲启动所需 graph。循环内容与缓存语义应固定，不能据重复内容的命中宣称服务容量提高。
