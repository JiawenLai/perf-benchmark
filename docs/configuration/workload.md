# Workload 配置

`[workload]` 决定请求何时发出、同时最多有多少请求在途、数据耗尽或停止发压后如何结束。`kind` 是判别字段：选择不同 `kind` 后，可用字段也完全不同。

## 五种 workload 怎么选

| `kind` | 调度模型 | 适合场景 | 自动选择的 unit |
|---|---|---|---|
| `fixed-concurrency` | 闭环：完成一个再补一个 | 固定并发基准、并发 sweep | `independent` |
| `request-rate` | 开环：按目标 RPS 产生到达事件 | 限定流量下的排队和延迟 | `independent` |
| `historical-replay` | 按历史创建时间回放 | 复现生产流量时间分布 | `independent` |
| `fixed-active-sessions` | 保持固定数量活跃会话 | 多轮会话并发 | `conversation` |
| `session-request-rate` | 请求率许可 + 会话准入 | 同时模拟 RPS 和会话流转 | `conversation` |

所有 workload 都有：

| 字段 | 类型 | 默认值 | 效果 |
|---|---|---|---|
| `kind` | 枚举 | 必填 | 选择 workload 配置结构和调度器。 |
| `drain_timeout_s` | 正数 | `60` | 停止产生新请求后，最多等待在途请求完成的秒数。超时后剩余请求不能继续无限拖延 trial。 |

`drain_timeout_s` 不是请求超时；单请求超时由 `target.timeout_s` 控制。

五种配置都会在 Trial 开始前解析为 frozen `TrialInput` 和 Trial 专属的
`ResolvedSchedulingPolicy`，并统一通过 `LoadEngine.run_trial(...)` 执行。Workload 配置决定策略
语义，但不会把 async loop、timer、task、cursor 或事件发布交给 plugin。相同 tick 内 Attempt
completion 优先于到期 timer/Permit 和新 input dispatch。

独立请求型 workload 都会在 Run 的 `ComponentGraph` 中显式冻结一个
`admission-policy`。内建默认值是 `always-admit`，因此配置文件不需要额外字段，但 manifest
仍能证明使用了哪个策略。策略只读取 immutable request snapshot，并返回 Admit、
Defer（absolute monotonic due time + reason）或 Reject（reason）；只有 Admit 才创建 Attempt。
Defer 到有限 Trial boundary 仍未准入时成为 Expired。Rejected/Expired 不算 HTTP failure，
request-rate 的 unmet Permit 也保持为另一类事实。

## `fixed-concurrency`

闭环模式会尽量保持固定数量的在途请求。服务响应越快，请求发送得越快，因此它适合测试指定并发下系统能自然达到的吞吐。

```toml
[workload]
kind = "fixed-concurrency"
concurrency = 8
duration_s = 120
on_exhaustion = "stop"
drain_timeout_s = 60
```

| 字段 | 类型 | 必填/默认值 | 效果 |
|---|---|---|---|
| `concurrency` | 正整数 | 必填 | 目标在途请求数，也是客户端最大并发槽位。 |
| `duration_s` | 正数/null | `null` | 有值时到达该时长后停止发新请求；为空时主要由数据耗尽结束。 |
| `on_exhaustion` | `stop`/`cycle` | `stop` | 数据耗尽时停止，或从选择集开头循环继续消费。 |

`on_exhaustion = "cycle"` 必须同时配置有限 `duration_s`，否则 workload 没有结束条件。循环会重复使用相同 unit，适合持续施压，但结果不再代表“每条样本只执行一次”。

## `request-rate`

开环模式按目标 RPS 生成请求到达事件，不等待前一个请求完成。服务跟不上时，在途请求会累积，直到 `max_in_flight_requests` 形成背压。

```toml
[workload]
kind = "request-rate"
request_rate = 20
arrival = "poisson"
burstiness = 1.0
seed = 2024
max_in_flight_requests = 100
duration_s = 300
drain_timeout_s = 60
```

| 字段 | 类型 | 必填/默认值 | 效果 |
|---|---|---|---|
| `request_rate` | 正数 | 必填 | 平均请求到达率，单位 requests/s。它是计划到达率，不保证服务实际完成吞吐等于该值。 |
| `arrival` | 枚举 | `poisson` | 到达间隔分布：固定、泊松或 gamma。 |
| `burstiness` | 正数 | `1.0` | 只影响 `gamma`。它作为 gamma shape；值越大，间隔越集中、流量越平滑，值越小越成簇。 |
| `seed` | 整数 | `2024` | 泊松/gamma 到达随机数种子，保证同配置可复现。 |
| `max_in_flight_requests` | 正整数 | 必填 | 客户端允许的最大在途请求数，防止服务变慢时无限堆积。达到上限时计划许可无法立即兑现。 |
| `duration_s` | 正数/null | `null` | 有值时限制产生到达事件的时长；为空时在 dataset 耗尽后结束。 |

`arrival` 取值：

| 取值 | 间隔效果 | `burstiness` |
|---|---|---|
| `deterministic` | 固定间隔 `1 / request_rate` | 不使用 |
| `poisson` | 指数分布间隔，均值仍为 `1 / request_rate` | 不使用 |
| `gamma` | gamma 分布间隔，均值仍为 `1 / request_rate` | shape 参数，控制离散程度 |

如果 `max_in_flight_requests` 太小，实际发压会被客户端并发上限截住；太大则可能在被测服务过载时造成大量排队、内存占用和超时。

## `historical-replay`

按每条请求的历史创建时间计算相对到达时刻。输入必须包含历史创建时间，并按历史时间排序。聊天历史使用 `adapter = "openai-messages"`，completion 历史使用 `adapter = "openai-completions"`，并搭配 `sampling.orderer = "historical-start-time"`。

```toml
[workload]
kind = "historical-replay"
time_scale = 2.0
max_in_flight_requests = 100
drain_timeout_s = 60
```

| 字段 | 类型 | 必填/默认值 | 效果 |
|---|---|---|---|
| `time_scale` | 正数 | `1.0` | 回放速度倍率。实际间隔 = 历史间隔 ÷ `time_scale`；`2.0` 为 2 倍速，`0.5` 为半速。 |
| `max_in_flight_requests` | 正整数 | 必填 | 回放期间的最大在途请求数。 |

缺少历史时间或数据时间倒序会在运行时失败。该模式没有 `duration_s`；结束点由历史数据耗尽决定。

## `fixed-active-sessions`

保持最多 `active_sessions` 条活跃会话。每条会话按 turn 顺序发请求，turn 之间应用 `think_time`；一个会话结束后，再从数据中补入新会话。

```toml
[workload]
kind = "fixed-active-sessions"
active_sessions = 32
max_in_flight_requests = 32
think_time = { kind = "fixed", seconds = 2.0 }
context = { kind = "recorded" }
duration_s = 300
```

| 字段 | 类型 | 必填/默认值 | 效果 |
|---|---|---|---|
| `active_sessions` | 正整数 | 必填 | 目标活跃会话数；处于 think time 的会话也属于活跃会话。 |
| `max_in_flight_requests` | 正整数 | 必填 | 所有会话合计可同时发送的请求上限。它可以小于 active sessions。 |
| `think_time` | 判别子表 | 必填 | turn 完成后到下一 turn 可发送前的等待策略。 |
| `context` | 判别子表 | `{ kind = "recorded" }` | 后续 turn 使用源数据记录上下文，还是拼接模型实际输出。 |
| `skip_first_turn` | 布尔 | `false` | 正式执行每条会话时从第二个 turn 开始；常用于已有首轮状态或特殊评估。 |
| `max_request_turns` | 正整数/null | `null` | 每条会话本次最多实际发送的 turn 数。 |
| `error_policy` | 枚举 | `end-session` | 单个 turn 失败后结束会话、重试、跳过或中止整个 trial。 |
| `max_turn_retries` | 非负整数 | `1` | `retry-turn` 的最大有界重试次数；其他 error policy 下不产生重试。 |
| `warmup_first_turn` | 布尔 | `false` | 正式阶段前先执行所有会话首轮，保存实际输出并用它初始化上下文。要求 append-actual-output。 |
| `duration_s` | 正数/null | `null` | 有值时限制正式阶段接纳/调度新工作；为空时执行到会话数据耗尽。 |

think time、context 和错误处理的所有子字段见 [会话配置](sessions.md)。

## `session-request-rate`

先按 `request_rate` 产生“可发送一个 turn”的许可，再由 `session_admission` 决定应该启动新会话还是调度已 ready 的会话。它同时受最大活跃会话数和最大在途请求数约束。

```toml
[workload]
kind = "session-request-rate"
request_rate = 20
arrival = "poisson"
burstiness = 1.0
seed = 2024
max_active_sessions = 100
max_in_flight_requests = 100
think_time = { kind = "fixed", seconds = 1.0 }
session_admission = { kind = "weighted-ready-vs-new", ready_weight = 3, new_session_weight = 1 }
ready_dispatch = "round-robin"
context = { kind = "append-actual-output", max_mb = 64 }
```

| 字段 | 类型 | 必填/默认值 | 效果 |
|---|---|---|---|
| `request_rate` | 正数 | 必填 | 所有会话 turn 合计的平均请求许可率，单位 requests/s。 |
| `arrival` | 枚举 | `poisson` | 请求许可的到达间隔分布，语义同 request-rate。 |
| `burstiness` | 正数 | `1.0` | gamma 请求许可的 shape 参数。 |
| `seed` | 整数 | `2024` | 请求到达、随机 ready 调度等共享的可复现种子。 |
| `max_active_sessions` | 正整数 | 必填 | 同时存在的活跃会话上限。到达上限后不能接纳新会话。 |
| `max_in_flight_requests` | 正整数 | 必填 | 所有会话合计的在途请求上限。 |
| `think_time` | 判别子表 | 必填 | turn 间等待策略。 |
| `session_admission` | 判别子表 | 必填 | ready 会话和新会话之间的准入策略。 |
| `ready_dispatch` | `fifo`/`round-robin`/`random` | `round-robin` | 存在多个 ready 会话时选择下一条会话的方法。 |
| `context` | 判别子表 | `{ kind = "recorded" }` | 会话上下文策略。 |
| `skip_first_turn` | 布尔 | `false` | 每条会话从第二 turn 开始正式发送。 |
| `max_request_turns` | 正整数/null | `null` | 每条会话最多发送的 turn 数。 |
| `error_policy` | 枚举 | `end-session` | turn 失败后的动作。 |
| `max_turn_retries` | 非负整数 | `1` | retry-turn 的重试边界。 |
| `warmup_first_turn` | 布尔 | `false` | 正式阶段前执行并缓存所有会话首轮结果；要求 append-actual-output。 |

该模式没有 `duration_s`，由选择的会话数据耗尽和调度状态自然结束。完整的会话子配置见 [会话配置](sessions.md)。

## 容易混淆的三个上限

| 字段 | 限制什么 |
|---|---|
| `concurrency` | fixed-concurrency 的目标在途请求数 |
| `max_in_flight_requests` | 开环/会话模式允许同时未完成的请求数 |
| `active_sessions` / `max_active_sessions` | 活跃会话数，包含等待 think time、ready 或当前有请求在途的会话 |

它们不是同一个概念。例如 `active_sessions = 100`、`max_in_flight_requests = 20` 表示可维护 100 条会话状态，但同一时刻最多只有 20 个请求真正发给服务。
