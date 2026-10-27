# 当前请求模式怎样组合

核对日期：2026-10-20。依据当前工作区代码、配置参考和 15 组直接配置解析检查，名称已统一为 Turn / Session 调度。本文解释实现行为与可预期的负载形态，没有运行真实模型压测；下文数值例子不是性能实测。

**目前的组合是：数据的单轮/多轮与上下文方式 → 选择一种调度 → 叠加预热、重复、扫描及停止条件。`request_rate` 和并发可以组合；`per-user` 目前没有独立实现。**

四种主 Scheduler 采用 `turn-closed-loop`、`turn-open-loop`、`session-closed-loop`、`session-open-loop`。`turn-*` 调度独立 Turn，要求每个输入 Session 恰好一轮；`session-*` 调度完整 Session，允许一轮或多轮。名称不改变领域层级，也不自动拆平多轮数据。

## 1. 先区分这些维度

| 维度 | 回答的问题 | 当前入口 |
| --- | --- | --- |
| 单轮 / 多轮 | 一个会话发一次请求，还是连续发多个请求？ | Normalization 产生 Session/Turn；Scheduler 校验并调度 |
| recorded / live / snapshot | 下一轮的上下文从哪里来？ | 数据准备及 Executor 协议能力 |
| 闭环 / 开环 | 完成后补充压力，还是按时间产生新负载？ | 四种主 Scheduler |
| 请求并发 C | 同时最多有多少个活跃请求 Attempt？ | `max_concurrency` |
| 活跃会话 S | 同时最多有多少段对话处于执行中？ | 多轮的 `max_active_sessions` |
| 请求速率 R | 全局每秒计划多少次请求到达？ | 开环的 `request_rate` |
| 会话速率 λ | 每秒计划引入多少段新对话？ | 多轮开环的 `session_rate` |
| 预热 | 正式测量前发送多少次准备请求？ | `application.preparation` |
| 重复 / 扫描 | 同一负载重复几次、参数测哪些档位？ | `repetitions` / `sweep` |
| 连接复用 | 每次请求建连，还是跨请求复用？ | Executor 的 `connection_scope` |

这些维度有明确约束，并非任意开关的笛卡尔积。

一个 Turn 可以因重发产生多个 Attempt；并发和请求 admission 管的是 Attempt。`stop.session_count` 数的是 Session，不能直接当作多轮请求数或含重试的 HTTP 次数。

## 2. 四种基础组合

| 模式 | 必填压力参数 | 可选并发限制 | 实际效果 |
| --- | --- | --- | --- |
| 单轮闭环 `turn-closed-loop` | `max_concurrency` | 已由 C 控制 | 每个 Session 恰好一轮；完成后补下一条，尽量维持 C 个活跃请求 |
| 单轮开环 `turn-open-loop` | `request_rate`、`max_pending_requests` | `max_concurrency` | 按全局速率产生请求；服务变慢时仍按计划产生负载，可能排队 |
| 多轮闭环 `session-closed-loop` | `max_active_sessions`、`max_concurrency` | 已由 S、C 控制 | 最多 S 段活跃对话，共享 C 个请求执行名额；同一段对话逐轮串行 |
| 多轮开环 `session-open-loop` | `session_rate`、`request_rate`、`max_pending_sessions`、`max_pending_requests` | `max_active_sessions`、`max_concurrency` | 新会话和请求各有独立到达时钟；下一轮仍必须等待上一轮结束 |

**闭环不会接受 `request_rate`。需要同时控制速率和并发，就选开环并设置 `max_concurrency`。**

多轮闭环要求 `S >= C`，否则配置解析直接失败。多轮开环没有这一条校验，但由于同一 Session 内串行，S 小于 C 时可能用不满 C。

`max_pending_*` 是排队保护，不是目标压力；队列溢出会失败并保留已接受的事实，不是无限排队。不开显式并发上限，也仍有 pending 容量等资源边界。

### 单轮闭环：看固定并发下的吞吐与延迟

例如 `C=16`：尽量维持 16 个请求在执行。响应越慢，单位时间内完成并补充的请求越少，因此实际 RPS 会下降。

在请求持续供应、无重试、开销较小的理想稳态下，若平均请求耗时为 2 秒，吞吐粗略约为 `16 / 2 = 8 req/s`。这只是估算；真实请求耗时、准备与清理、失败和服务调度都会影响结果。

适合回答：“16、32、64 并发时，吞吐与 TTFT/TPOT 怎样变化？”

### 单轮开环：看外部流量是否能被承接

例如 `R=20 req/s`、`C=16`。恒定到达时，计划间隔约 50 ms，但是否立即执行还受并发名额约束。

假设平均请求耗时约 2 秒，承接 20 req/s 理想上需要约 40 个同时在途请求。C=16 时容量不足，等待和调度落后会增加，可能最终溢出。**配置了 20 req/s 不代表实际发送或成功吞吐已经达到 20 req/s。**

适合回答：“持续涌入 20 req/s 时，系统是否排队、过载或延迟恶化？”应同时看目标到达、实际 admission、成功吞吐、调度滞后与负载有效性。

### 多轮闭环：看同时进行很多段对话的压力

例如 `S=32`、`C=8`、每段对话 5 轮：

- 最多 32 段对话处于活跃状态，最多 8 个请求同时执行。
- 每段对话必须等本轮结束，才能继续下一轮；其他对话可以穿插执行。
- 对话结束后再引入下一段，受停止条件及数据供给约束。
- 32 段对话不等于 32 个同时执行的请求，也不等于固定 32 个持久用户身份。

S 比 C 大，可以提供更多候选对话，但不会绕过 C 增加请求并发，也不承诺用户间严格公平。

### 多轮开环：分别约束新对话和总请求压力

例如 `session_rate=2/s`、`request_rate=10/s`，平均每段 5 轮，且无重试、提前失败或取消。长期潜在请求需求约为 `2 × 5 = 10 req/s`。

如果把请求速率设为 6/s，会话带来的潜在需求高于请求节奏，积压可能增长。如果设为 30/s，而当前只有少量可执行后续轮，实际请求流量也不会凭空达到 30/s。

它模拟的是“新会话持续进入，同时控制全局请求到达”，不是“每个用户每秒发 10 次”。响应时延和对话因果关系始终约束实际请求供给。

## 3. 单轮、多轮与上下文的组合

切换 Scheduler **不会自动把单轮数据变成多轮数据，也不会替你拆平多轮数据**。

- 单轮 Scheduler 要求每个 Session 恰好一个 Turn。
- 多轮 Scheduler 接受任意非空 Session，包括只有一轮的会话。
- 例如 ShareGPT Normalization 有 `multi_turn` 与 `live_continuation`；`live_continuation=true` 要求 `multi_turn=true`。

以 Chat 的上下文构造为例：

| 上下文 | 后续请求使用什么历史 | 效果 |
| --- | --- | --- |
| `recorded` | 数据集记录的历史回答 | 后续输入比较稳定，便于在不同服务、模型之间控制负载 |
| `live` | 本次实际生成的历史回答 | 更接近真实连续对话；前轮输出会改变后轮输入长度与内容 |
| `snapshot` | 已准备好的完整请求快照 | 重放既有请求；不能仅凭含历史消息就认定存在运行时轮间依赖 |

因此，同为“多轮闭环 C=8”，recorded 和 live 的压力并不完全相同：live 可能随模型输出逐轮改变后续 prefill 负载。具体协议能否构造这些上下文，还要符合对应 Executor 的输入契约。

## 4. per-user 当前到底支持到哪一步

当前没有独立的 `per_user` 调度参数，也没有通用 `think_time` 参数。直接配置这两个键会被拒绝。

| 你说的 per-user 是什么 | 当前能否表达 |
| --- | --- |
| 每个用户一次只能发一个请求，按轮继续 | 可以用“一段 Session 对应一段用户对话”近似；Session 内串行 |
| 同时 100 段用户对话 | 多轮闭环 `max_active_sessions: 100`；另设请求并发 C |
| 每个用户独立固定 RPS | 不支持；`request_rate` 是全局请求节奏 |
| 每个用户回答后思考 2 秒再发下一轮 | 普通四种 Scheduler 不支持通用思考时间配置 |
| 一个用户完成会话后，保留身份继续下一段会话 | 没有独立的持久 User 调度层 |
| 每个用户固定 API Key | 当前 `api_keys` 是每次 Attempt 独立采样，不提供用户黏性分配 |
| 每个用户固定长连接 | `connection_scope: session` 只在该 Session 生命周期内复用，不跨会话维持用户身份 |
| `*_per_user` 指标 | 当前指标文档明确未输出这一组指标 |

如果你要的是“100 个连续对话中的用户”，可用 `S=C=100` 表达并发对话压力。如果要的是“100 个持久用户，每人有独立速率、思考时间、身份与连接”，目前尚不是完整支持。

已有时间线/因果 trace 回放可以表达来源数据中的时序或依赖，但不能因此把它当作通用虚拟用户模型。

## 5. 预热怎样叠加

预热属于应用层，在**每个 Trial** 正式执行前运行，因此普通重复、每个 sweep 档位的每次重复都会各自预热。

```text
Run
  → Trial 1：预热 N 个 Turn → 正式调度 → 收尾
  → Trial 2：预热 N 个 Turn → 正式调度 → 收尾
  → …
```

当前行为：

1. 从 Selector 选中的数据开头，按 Session/Turn 顺序**串行**执行 `warmup_requests` 个 Turn。
2. 不采用正式 Scheduler 的 C、R 或 retry/cancel 策略；每个预热 Turn 直接执行一次。
3. 多轮预热保留 recorded/live 上下文，可以在一个 Session 中途达到数量后停止。
4. 数据不足指定 Turn 数直接失败，不靠循环补齐。
5. 正式 Trial 仍从选中数据集开头执行，不跳过已经预热的样本。
6. 预热请求不写正式 Attempt/Turn 指标；会保存准备阶段的事实。

启用条件是 `adapter: vllm|sglang`、`exclusive: true`，并要求 Executor 的 `cache_isolation: salt` 或 `first_turn_prefix`。这里的 `exclusive` 是服务独占声明。

服务准备、正式首个 cycle、后续 cycle 使用不同缓存作用域。`salt` 发送后端字段，`first_turn_prefix` 在完整请求的首条有效 user 内容或 completions prompt 前注入 marker；后者限 Chat、Responses 和 Completions。不主动清空服务缓存；客户端已发送机制不代表后端隔离已经验证。因此，这种服务准备不能直接解释成“让正式请求命中同一批 prefix cache”，也不等同于每个 Trial 前重启模型或完全冷启动。AgentX 同树 t* warmup→profiling 共享作用域，是独立的调度能力。

### 预热、load、prefetch 各自做什么

| 能力 | 发生在哪 | 效果与边界 |
| --- | --- | --- |
| `warmup_requests` | 每个 Trial 正式调度前 | 发真实准备请求，不进入正式请求指标 |
| `load` | 正式 Trial 内 | 共享 ramp_up_s/hold_s；闭环控制请求并发许可，开环从零升至目标率；GuideLLM各步也复用同一计划 |
| `prefetch` | 单轮开环测量时钟前 | 准备客户端输入，不是向服务发送预热请求；`all` 只适用于有限输入 |

load 与 stop 互斥；formal hold 与 overall 并列，metrics.steady 仍只定义占用窗口。

## 6. Sweep 可以怎么组合

普通 sweep 每次只改变一个轴，其他参数固定；档位和重复 Trial 严格串行。

| Scheduler | 普通 sweep 支持的轴 |
| --- | --- |
| 单轮闭环 | `max_concurrency` |
| 单轮开环 | `max_concurrency`、`request_rate` |
| 多轮闭环 | `max_concurrency`、`max_active_sessions` |
| 多轮开环 | `max_concurrency`、`max_active_sessions`、`request_rate`、`session_rate` |

### 三类扫描要分开理解

| 扫描 | 配置 | 结果含义 |
| --- | --- | --- |
| 固定档位 | `sweep.axis + values`，可选 `slo` | 按给定顺序测全部档位；有 SLO 时检查各点，不因一次 SLO 失败自动结束后续档位 |
| 自适应容量搜索 | `sweep.axis + search + slo` | 在有限范围与 Trial 预算内探测、缩小边界并复测；有效性不足是 `indeterminate`，不能当成容量已确认 |
| GuideLLM 风格扫描 | 单轮开环的 `sweep.kind: guidellm` | 先测同步 C=1，再测吞吐基线，然后在实测成功吞吐之间插值生成 constant/Poisson 速率档位 |

重要约束：

- `values` 与 `search` 二选一；`search` 必须有 SLO。
- `search` 可与 load 组合，但其 SLO/validity 使用完整 hold；显式选择其他窗口会拒绝。
- 同一普通 sweep 不支持同时扫 C 和 R；二维网格需拆成多份配置或外层串行实验。
- 多轮闭环的每个扫描点都必须满足 `S >= C`。
- 普通非 sweep 的 `repetitions` 默认是 **1**；普通 sweep 未指定时默认是 **3**。
- 固定 4 档、每档重复 3 次，正常完整执行就是 12 个 Trial；启用预热时对应 12 次预热。
- 自适应 `max_trials` 计算实际 Trial 次数，包括重复和边界复测，不只是参数点数。
- 当前不能写 `max_concurrency: [1,2,4]`；校验器要求整数。列表档位应写到 `sweep.values`。

**GuideLLM 路径有一个当前实现缺口：**解析器接受 `repetitions`，但 `run_guidellm_sweep()` 不展开重复，不能期待 `repetitions: 3` 自动把每个步骤跑三遍。它也不接受普通 sweep 的 `axis/values/search/slo` 字段。这是执行代码的现状，不应把“解析通过”当成“组合生效”。

`sweep_size: 5` 的常规完整 GuideLLM 序列为：同步基线、吞吐基线、3 个插值档位。无有效吞吐、取消等情况可能提前结束。两项基线不使用基础 `request_rate` 限流，插值档位读取正式 Metrics 的成功吞吐。

## 7. 几种有明确目的的配置组合

以下是 **Run YAML 的局部片段**，需合并到现有完整八 Stage 配置；不会单独构成可运行配置。

### A. 单轮并发曲线

```yaml
pipeline:
  scheduler:
    plugin: turn-closed-loop
    settings:
      repetitions: 3
      stop: {session_count: 1000}
      on_exhausted: cycle
      sweep:
        axis: max_concurrency
        values: [1, 8, 16, 32]
```

正常完整运行 12 个 Trial。效果：比较并发提高时吞吐、延迟和失败情况；可另外加入 SLO。同名固定 `max_concurrency` 不必再写。

### B. 固定外部速率，附加请求并发保护

```yaml
pipeline:
  scheduler:
    plugin: turn-open-loop
    settings:
      request_rate: 20
      max_concurrency: 64
      max_pending_requests: 256
      arrival_distribution: poisson
      stop: {session_count: 1000}
      on_exhausted: cycle
```

效果：随机间隔到达，长期目标为 20 req/s；最多 64 个活跃请求。实际完成时间与吞吐仍由服务能力和排队决定。

### C. 多轮连续对话压力

```yaml
pipeline:
  scheduler:
    plugin: session-closed-loop
    settings:
      max_active_sessions: 100
      max_concurrency: 32
      stop: {session_count: 1000}
      on_exhausted: cycle
```

效果：最多 100 段活跃对话竞争 32 个请求名额。应搭配真正产生多轮 Session 的数据配置。若要每段活跃对话都有机会同时执行一轮，可改为 `S=C=100`；这仍不是每用户独立速率。

### D. 多轮流量与请求速率分开控制

```yaml
pipeline:
  scheduler:
    plugin: session-open-loop
    settings:
      session_rate: 2
      request_rate: 10
      max_active_sessions: 100
      max_concurrency: 32
      max_pending_sessions: 256
      max_pending_requests: 256
      stop: {session_count: 1000}
      on_exhausted: cycle
```

效果：计划每秒引入 2 段会话，全局请求节奏为 10 req/s；实际请求数量和时序受轮数、前轮完成以及失败/取消影响。

### E. 给上述组合叠加每 Trial 预热

在现有 Executor settings 内增加 `cache_isolation: salt` 或受支持的 `cache_isolation: first_turn_prefix`，并在 Run 顶层增加：

```yaml
application:
  preparation:
    adapter: vllm
    exclusive: true
    warmup_requests: 10
    timeout_seconds: 60
```

效果：每个 Trial 先串行预热 10 个 Turn，再执行原来的负载配置。它不会变成“以正式 C/R 预热 10 次”。

## 8. 其他可叠加项和容易误读的结果

**到达分布。** 两种开环当前实现都接受 `constant`、`poisson`、`gamma`；Gamma 需要正数 `gamma_shape`。小于 1 表示更强突发。配置参考部分注释还只列前两者，代码已经支持第三种。

**连接作用域。** 以 Chat 的已记录契约为例，`request` 每 Attempt 新建连接；`session` 在同一会话轮间及重试间复用；`trial` 可跨 Session 复用。因此单轮 + session 基本没有轮间复用机会，多轮 + session 才能观察连续对话复用；连接模式独立于负载调度，不提供 per-user 速率。

**retry / cancel。** 四种主 Scheduler 可配置这些策略。重发增加 Attempt 工作量，会影响实际负载；最终 Attempt 决定 Turn 主指标，全部 Attempt 分别保留。取消后的继续规则影响后续轮是否执行，不能把取消后的未执行轮补成请求失败。

**停止条件。** 不配置 `stop` 时默认将选择后的数据运行一遍。有 `stop` 时必须选择 `session_count` 或 `duration_s` 之一，并明确 `on_exhausted: cycle|error`。cycle 重放数据并产生新的执行身份，不是追加同一用户的后续对话。

**时长与 sweep。** `stop.duration_s` 是单个 Trial 的负载时限，不含全部准备和收尾墙钟时间。达到时限可能留下 cancelled Session/Trial；普通 sweep 检查到 cancelled 会停止后续点。不能仅凭“5 档 × 60 秒”保证所有档位都执行完。需要固定档位完整比较时，Session 数停止条件更容易控制；持续时长测试应保留实际终态和终止原因。

**负载有效性。** 吞吐低可能来自服务慢，也可能来自输入供给不足、轮间因果依赖、并发上限或客户端落后。SLO 通过不自动证明达到了目标压力；容量搜索应保留 `indeterminate`。

**实验外层。** 同部署内扫负载参数用 Trial；不同模型、部署或多维组合可拆为独立 Run，再用串行 experiment 比较。预热和重复不能消除配置之间的缓存、数据长度或生成参数差异。

## 9. 本次核对范围与源码入口

执行了 15 组直接配置解析检查，确认四种基础配置可接受，以及以下边界：闭环拒绝 request_rate；多轮闭环拒绝 S<C；拒绝 per_user/think_time；拒绝并发列表；普通 sweep 默认重复 3 次；支持 Gamma；多轮开环要求双速率；GuideLLM 接受 repetitions 但拒绝普通 slo；容量 search 的 load 选窗规则见 2026-10-22 的爬坡与保持说明。

GuideLLM 重复未展开、预热串行、同 Session 轮次串行等结论来自当前执行代码。本次调整统一 Scheduler 命名与引用，未改变调度算法和计时语义；未运行真实服务性能测试，也未据此声称真实负载或后端缓存隔离已验收。

| 证据 | 内容 |
| --- | --- |
| [单轮闭环](../perf_benchmark/plugins/scheduler/turn_closed_loop/__init__.py#L20) | 参数校验与并发负载 |
| [单轮开环](../perf_benchmark/plugins/scheduler/turn_open_loop/__init__.py#L26) | 速率、可选并发、GuideLLM 分支 |
| [多轮闭环](../perf_benchmark/plugins/scheduler/session_closed_loop/__init__.py#L20) | S/C 校验和分离 |
| [多轮开环](../perf_benchmark/plugins/scheduler/session_open_loop/__init__.py#L20) | 双速率与双上限 |
| [公共调度](../perf_benchmark/pipeline/scheduling/mechanics.py#L61) | 公共参数、到达分布、停止、load、重发与轮次决策 |
| [普通 sweep](../perf_benchmark/pipeline/scheduling/sweep.py#L41) | 扫描限制、重复默认值、搜索与有效性 |
| [GuideLLM sweep](../perf_benchmark/plugins/scheduler/turn_open_loop/guidellm.py#L465) | 实际步骤循环，不展开 repetitions |
| [预热实现](../perf_benchmark/app/preparation.py#L30) | 配置约束、串行请求、结果与失败处理 |
| [准备与实验说明](experiments-and-control.md#L41) | 每 Trial 预热、缓存盐、外层实验 |
| [连接与请求契约](plugin-runtime.md#L218) | 连接作用域、测量与协议边界 |
| [ShareGPT 上下文](../perf_benchmark/plugins/normalization/sharegpt/__init__.py#L19) | multi_turn 与 live_continuation |
| [指标口径](serving-benchmark-metrics.md#L111) | 未输出 per-user 指标组 |

如后续要做“自然语言选模式”，智能判断适合把用户意图映射到候选组合；最终参数合法性、调度、计时和 SLO 仍由确定代码控制。这个边界符合 [TypeSafe 的构建指南](https://docs.typesafe.ai/concepts/how-to-build-with-system-one.md)，属于后续机会，不是当前已有能力。
