# 会话配置

本页展开 `fixed-active-sessions` 和 `session-request-rate` 共用的子配置。会话 workload 必须使用：

```toml
[dataset]
builder = "conversation"
```

## 会话 turn 范围

| 字段 | 默认值 | 效果 |
|---|---|---|
| `skip_first_turn` | `false` | 为 `true` 时每条会话从 ordinal 1，即第二个 turn 开始。第一个 turn 不计入 `max_request_turns`。 |
| `max_request_turns` | `null` | 限制本次实际发送的 turn 数；为空时直到源会话结束。 |
| `warmup_first_turn` | `false` | 先在 warmup phase 执行每条会话的第一个 turn，缓存模型实际输出；正式 phase 再以该输出作为上下文种子继续会话。 |

`warmup_first_turn` 和 `skip_first_turn` 用途不同：前者真的发送首轮但把它归入 warmup；后者直接跳过源数据首轮。`warmup_first_turn` 必须使用 `append-actual-output` context。

## Context

Context 决定发送后续 turn 时使用什么历史消息。

### `recorded`

```toml
[workload]
context = { kind = "recorded" }
```

| 字段 | 类型 | 默认值 | 效果 |
|---|---|---|---|
| `kind` | 固定值 `recorded` | `recorded` | 每个 turn 直接使用 dataset 中已经记录好的完整输入。模型本次实际回答不会写入后续 turn。 |

适合离线录制会话的可复现重放。优点是不同服务看到相同输入；缺点是后续问题可能基于数据中的标准回答，而不是本次模型的真实回答。

### `append-actual-output`

```toml
[workload]
context = { kind = "append-actual-output", max_bytes = 67108864 }
```

| 字段 | 类型 | 默认值 | 效果 |
|---|---|---|---|
| `kind` | 固定值 `append-actual-output` | `append-actual-output` | 将当前 turn 的输入消息和模型实际生成的 assistant 文本追加到会话状态，供下一 turn 使用。 |
| `max_bytes` | 正整数 | `67108864`（64 MiB） | 单会话累计上下文 JSON 编码字节上限。超限时抛出内存边界错误，不会留下半追加状态。 |

适合真实多轮交互、MT-Bench 等后续 turn 必须依赖当前模型回答的场景。它会让不同模型在后续 turn 收到不同上下文，因此跨模型结果更贴近真实交互，但输入不再完全一致。

## Error policy

```toml
[workload]
error_policy = "retry-turn"
max_turn_retries = 2
```

| `error_policy` | turn 失败后的效果 |
|---|---|
| `end-session` | 立即结束当前会话，其他会话继续。默认值。 |
| `retry-turn` | 重试当前 turn，达到 `max_turn_retries` 后结束当前会话。 |
| `skip-turn` | 放弃失败 turn，继续调度该会话的下一 turn。上下文是否连贯取决于 context 和数据。 |
| `abort-trial` | 终止整个 trial，适合任何请求失败都不可接受的验证场景。 |

`max_turn_retries` 是非负整数，默认 `1`。只有 `retry-turn` 使用它；设为 `0` 时失败后不会再次尝试，效果会收敛为结束会话。

## Think time

Think time 从当前 turn 请求完成后开始计算，结束后会话进入 ready 状态。

### `zero`

```toml
think_time = { kind = "zero" }
```

不主动等待。前一 turn 完成后，下一 turn 立即具备调度资格；实际发送仍受请求率、ready 队列和最大在途请求数限制。

### `fixed`

```toml
think_time = { kind = "fixed", seconds = 2.0 }
```

| 字段 | 类型 | 必填/默认值 | 效果 |
|---|---|---|---|
| `seconds` | 非负数 | 必填 | 每个 turn 之间固定等待的秒数；允许 `0`。 |

### `distribution`

```toml
think_time = {
  kind = "distribution",
  distribution = "lognormal",
  mean_seconds = 3.0,
  stddev_seconds = 1.5,
  minimum_seconds = 0.2,
  maximum_seconds = 15.0,
  seed = 2024
}
```

| 字段 | 类型 | 必填/默认值 | 效果 |
|---|---|---|---|
| `distribution` | `uniform`/`exponential`/`lognormal` | 必填 | 选择随机等待时间分布。 |
| `mean_seconds` | 正数 | 必填 | 分布目标均值秒数。 |
| `stddev_seconds` | 非负数/null | `null` | uniform 和 lognormal 必填；exponential 禁止配置，其标准差等于均值。 |
| `minimum_seconds` | 非负数 | `0` | 采样后应用的下限截断。 |
| `maximum_seconds` | 正数/null | `null` | 采样后应用的上限截断；不能小于 minimum。 |
| `seed` | 整数 | `2024` | 随机数种子。 |

分布细节：

| 分布 | 参数规则 | 常见效果 |
|---|---|---|
| `uniform` | 需要 mean 和 stddev，且 `mean >= sqrt(3) * stddev` | 在均值两侧有限区间内均匀变化 |
| `exponential` | 只配置 mean，不能配置 stddev | 右偏，短等待多、偶尔很长 |
| `lognormal` | 需要正 mean 和 stddev | 右偏但形状更可调，常用于模拟用户思考时间 |

minimum/maximum 是采样后的截断，所以启用截断后，最终样本的实际均值可能不再严格等于 `mean_seconds`。

### `recorded-completion-gap`

```toml
think_time = { kind = "recorded-completion-gap" }
```

等待时间取：

```text
下一 turn 的历史创建时间 - 当前 turn 的历史完成时间
```

负值按 0 处理。当前 turn 必须有历史完成时间，下一 turn 必须有历史创建时间，否则会话失败。它复现的是历史请求完成后用户真正等待了多久。

### `arrival-gap-approximation`

```toml
think_time = { kind = "arrival-gap-approximation" }
```

等待时间取：

```text
相邻两 turn 的历史创建时间差 - 本次当前请求实际耗时
```

负值按 0 处理。只要求相邻 turn 都有历史创建时间，适合源数据没有历史完成时间的情况。由于减的是本次实际延迟，它会尽量维持历史“请求开始到下一请求开始”的节奏。

## Session admission

`session_admission` 只属于 `session-request-rate`。每当请求率调度器提供一个许可时，它决定优先调度 ready 会话还是创建新会话。

### `weighted-ready-vs-new`

```toml
session_admission = {
  kind = "weighted-ready-vs-new",
  ready_weight = 3,
  new_session_weight = 1,
  seed = 2024
}
```

| 字段 | 类型 | 必填/默认值 | 效果 |
|---|---|---|---|
| `ready_weight` | 正数 | 必填 | ready 会话的相对选择权重。 |
| `new_session_weight` | 正数 | 必填 | 新会话的相对选择权重。 |
| `seed` | 整数 | `2024` | 加权随机选择种子。 |

当两类都可用时，示例约有 75% 机会选择 ready、25% 选择新会话；如果只有一类可用，就直接选择可用的一类。权重控制的是选择倾向，不是固定比例保证。

### `fixed-session-arrival-rate`

```toml
session_admission = {
  kind = "fixed-session-arrival-rate",
  session_rate = 2,
  arrival = "poisson",
  burstiness = 1.0,
  seed = 2024
}
```

| 字段 | 类型 | 必填/默认值 | 效果 |
|---|---|---|---|
| `session_rate` | 正数 | 必填 | 新会话平均创建率，单位 sessions/s。它独立于 workload 的 turn `request_rate`。 |
| `arrival` | 枚举 | `poisson` | 新会话到达分布：deterministic、poisson 或 gamma。 |
| `burstiness` | 正数 | `1.0` | gamma 的 shape 参数，越大越平滑。 |
| `seed` | 整数 | `2024` | 新会话到达随机数种子。 |

新会话尚未到达或已达到 `max_active_sessions` 时，会优先消费 ready 会话；如果也没有 ready 会话，请求许可暂时无法产生请求。

### `historical-session-arrival`

```toml
session_admission = { kind = "historical-session-arrival", time_scale = 2.0 }
```

| 字段 | 类型 | 默认值 | 效果 |
|---|---|---|---|
| `time_scale` | 正数 | `1.0` | 实际会话开始间隔 = 历史间隔 ÷ time_scale；`2.0` 是 2 倍速，`0.5` 是半速。 |

会话数据必须包含历史开始时间并按时间升序；缺失或倒序会失败。

## Ready dispatch

`ready_dispatch` 只决定多个 ready 会话之间选谁，不决定新会话准入。

| 取值 | 效果 |
|---|---|
| `fifo` | 按进入 ready 队列的先后顺序调度 |
| `round-robin` | 在活跃会话间轮转，默认值，避免单条会话长期独占 |
| `random` | 使用 workload `seed` 从 ready 会话中随机选择 |

## 完整示例

```toml
[dataset]
path = "data/conversations.jsonl"
format = "jsonl"
adapter = "conversation-recipe"
recipe = "openai-conversation"
builder = "conversation"
work_dir = "work/sessions"

[workload]
kind = "session-request-rate"
request_rate = 20
arrival = "poisson"
max_active_sessions = 100
max_in_flight_requests = 50
think_time = { kind = "distribution", distribution = "lognormal", mean_seconds = 3, stddev_seconds = 1.5 }
session_admission = { kind = "weighted-ready-vs-new", ready_weight = 3, new_session_weight = 1 }
context = { kind = "append-actual-output", max_bytes = 67108864 }
```

这些子配置都是由 `kind` 判别的严格结构。例如随机分布的 `kind` 必须写 `distribution`，具体分布再写到 `distribution` 字段。
