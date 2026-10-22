# 爬坡持续施压：改进方案与实施计划

日期：2026-10-22。设计基线：`d43f7485`。本文记录已批准的实施方案；实现及验收状态见[实施验证记录](ramp-hold-validation-2026-10-22.md)。调研阶段的测试结果不作为实现验收证据。

## 1. 推荐方案

在现有四个普通 Scheduler 上统一支持 **ramp-up → hold → drain**，同时交付明确的 `hold` 统计窗口与负载有效性判定。闭环控制活动 Attempt 并发，开环控制独立到达率，继续复用公共时钟、准入、worker、Metrics 与 SQLite 链路。

配置只新增一个窄的 `load` 对象，表达爬坡时长和保持时长。目标值继续由 `max_concurrency`、`request_rate`、`session_rate` 表达。既有的分散升压入口在替换完成后删除，不留别名或转换层。

最终用户应能直接表达：

> 用 60 秒把请求并发从 1 增加到 128，然后在目标并发下持续发压 300 秒，最后排空已接受的工作；同时看全程与保持阶段的时延、吞吐和负载履约。

需要准确承诺的是“按曲线调整许可并持续补位”，实际在途是否达到目标由观测与 validity 证明。不会因为配置了 hold 就把这一段自动判成统计稳态，也不承诺目标负载超过服务能力时 P 阶段不再积压。

## 2. 配置与行为契约

以下是**计划新增的配置**，当前版本不支持 `load`。

### 2.1 并发爬坡

```yaml
pipeline:
  scheduler:
    plugin: turn-closed-loop
    settings:
      max_concurrency: 128
      load:
        ramp_up_s: 60
        hold_s: 300
      on_exhausted: cycle
```

- t0 为资源准备完成后，公共 Scheduler 真正开始发压的单调时钟起点。
- 0–60 秒：允许的活动 Attempt 数从 1 增至 128；完成后只补到当前许可，不能提前补满最终并发。
- 60–360 秒：继续以 128 为并发许可上限补位。
- 360 秒：停止产生新 Session、Turn 和 retry 的 offer，进入排空。
- `hold_s` 是保持阶段长度，因此本例计划发压总长为 360 秒，排空时间另计。

### 2.2 到达率爬坡

```yaml
pipeline:
  scheduler:
    plugin: turn-open-loop
    settings:
      request_rate: 20
      arrival_distribution: poisson
      max_concurrency: 128
      max_pending_requests: 256
      load:
        ramp_up_s: 60
        hold_s: 300
      on_exhausted: cycle
```

这里的 `request_rate: 20` 始终是**目标平均到达率**：60 秒内从零线性增加到 20 req/s，再保持 300 秒。constant、Poisson、Gamma 复用同一条目标强度曲线，各自保留确定性节拍或随机间隔语义。

`max_concurrency` 仍是开环准入保护上限，不是随时间爬坡的目标，不保证实际并发为 128。达到上限后的等待、迟到准入和 pending 过载都保留证据；不会为了维持低 TTFT 静默降低目标速率。

### 2.3 校验规则

| 项目 | 规则 |
| --- | --- |
| `load.ramp_up_s` | 必填、有限数、≥0；0 表示直接进入 hold |
| `load.hold_s` | 必填、有限数、>0；不沿用 plateau 的 86400 秒上限 |
| 未知字段 | 启动前拒绝；布尔值不能冒充数值 |
| `load` 与 `stop` | 互斥；避免总时长与保持时长形成两套停止配置 |
| `on_exhausted` | 配置 load 时必须显式选 `cycle` 或 `error`，沿用数据集耗尽策略 |
| 不配置 load | 继续支持独立的按 Session 数或总 duration 停止模式；这是不同运行能力，不做配置回退 |
| Trace Scheduler | 拒绝 load；保留来源时间与现有 time-scale 语义 |
| 重复实验、sweep | 每个独立 Trial 应用同一 load 规则；扫描轴改变目标值，不把连续时间片当独立 Trial |

第一版固定并发起点为 1、到达率起点为 0。当前需求不增加起始值、任意阶段列表、曲线插件、settle 自动判定或下降曲线配置。将来确有需求时沿 typed LoadProfile 扩展，不先建通用工作流引擎。

### 2.4 多轮模式的控制轴

- `session-closed-loop`：爬坡对象仍是全局活动 Attempt 上限 `max_concurrency`；`max_active_sessions` 保持独立固定上限，不将“会话活跃”混称为“请求正在执行”。同 Session 的 Turn 始终串行。
- `session-open-loop`：Session 和 Request 两个时钟使用同一 ramp/hold 时间区间，分别从零增长到各自的 `session_rate`、`request_rate`。两者使用独立随机流；后续 Turn 仍须满足会话因果和前一轮完成条件。
- 不同时提供“动态 Session 用户数”这条新控制轴。若以后要模拟包含 think time 的有限用户群，需要单独定义用户模型，不能借这次改动隐式引入。

## 3. 确定性调度实现

### 3.1 一个计划起点，固定保持边界

令 D 为 ramp_up_s，H 为 hold_s：

```text
load_started_ns = t0
hold_start_ns   = t0 + D
hold_end_ns     = t0 + D + H
```

边界使用纳秒整数。所有阶段均为半开区间。到达 hold_start 不等待“第一次达到 95% 占用”；到达 hold_end 不因表现不好自动延长或重置计时。未达到目标是负载有效性证据，不是延长试验的理由。

配置解析后形成冻结 `RampHoldPlan(ramp_up_s, hold_s)`，置于 `LoadProfile`。`TrialPlan.stop.duration_s` 从 D+H 派生，用户不能另外填写；冻结前验证二者一致。必须在 `TrialController.open()` 用 Selector 数量补默认 stop 之前形成派生时长，避免小数据集把 300 秒保持意外解析成只跑一遍。

### 3.2 并发爬坡复用标准 Semaphore

目标为 C 时，D>0：

```text
C_allowed(t) = 1 + floor((C - 1) × clamp(t/D, 0, 1))
```

D=0 时从 C 开始；C=1 时始终为 1。此公式控制的是准入许可，不是对实际并发的估算。

现有 `BoundedAttemptGate` 已使用 `asyncio.Semaphore`，本次只有单调升压，**无需先替换成可任意缩放的自制 limiter**：

1. 有 ramp 时 Semaphore 从 1 个许可开始；无 ramp 时仍从最终 C 开始。
2. 每个 Trial 只使用一个共享的定时 handle，在下一次许可增长时唤醒。
3. 回调按当前绝对时间计算应开放总许可，调用公开 `Semaphore.release()` 增加差额。迟到唤醒合并已到期的增长，不逐个补跑过期回调。
4. Attempt 完成继续由现有幂等 `AttemptLease.release()` 归还其已借许可；已经开放的总许可与当前空闲许可分开计数，禁止读写 Semaphore 私有 `_value`。
5. 到达最终 C、停止或取消时撤销 handle；无 load 的运行不创建 ramp timer。

这样复用标准库的等待/唤醒和已有 gate，不每请求 sleep，不每 token 调度，不创建每请求周期任务。许可增长不等于增加 worker：worker 和 ready window 保持最终资源上限，实际 HTTP 活动量由 gate 控制。

短请求在 ramp 期间不断完成时，也只能补到 C_allowed(t)，这正是现有“只把前 C 个请求慢慢发出去”无法保证的行为。

### 3.3 到达率采用统一的积分强度时钟

最终目标为 R，D>0：

```text
λ(t) = R × t/D                   0 ≤ t < D
λ(t) = R                         t ≥ D
Λ(t) = R × t²/(2D)               0 ≤ t < D
Λ(t) = R × (t - D/2)             t ≥ D
```

复用 `RateClock` 的绝对目标与 seed，统一用 Λ 的逆函数得到目标时刻：constant 使用连续整数累计工作量；Poisson 使用累计指数间隔；Gamma 使用既有形状参数对应的累计间隔。Gamma 在这里是经过时间变换的 renewal 模型，不把它命名为 Poisson。

从零开始的 ramp 不强塞 t0 瞬时请求；constant 第一个目标由 Λ(t)=1 求出，Poisson/Gamma 由其首个随机累计间隔求出。D=0 时沿用现有时钟的 t0 首个目标，之后使用对应分布间隔；未配置 load 的时钟起点也保持现状。测试分别核对首个目标和半开截止边界，计划数量按各自过程计算，不能一律额外加 1 后再用容差掩盖。

客户端落后时保留原 target_ns，记录 lateness；不改成从“现在”重排，也不补出伪造发送事实。本次不增加可配置追赶策略。截止时刻不再生成新 offer；负载未实现由 lag、coverage 和 admission 证据说明。

### 3.4 准入与测量顺序

执行链继续是：

```text
Scheduler plan / arrival clock
  → bounded offer / ready / admission
  → SessionRunner / ExecutionEngine
  → protocol runtime / transport
  → immutable facts
  → Metrics → Saver → SQLite / Parquet → ResultReader
```

准入等待、爬坡等待和准备不进入 TTFT/ITL/TPOT/E2E 的传输计时。客户端等待与调度滞后另算。输入正文仍使用现有 BlobStore、mmap 和生命周期，不提前按最终请求总数准备正文。

## 4. 排空、取消与提前结束

**排空边界沿用当前“停止新 offer，完成已经接受的 Attempt”合同。** 不能把它简化写成“截止后绝不再发送 HTTP”。

| 情形 | 行为与记录 |
| --- | --- |
| 正常到达 hold_end | 不再产生新 Session、Turn 或 retry offer；结束原因为 `load_duration_elapsed` |
| 截止前已 offered，尚未取得并发许可 | 继续按原合同准备、准入和收尾；可能在 drain 才真正发送，单列 deferred admission |
| 多轮 Session 仍有未 offered Turn | 不开启这些 Turn；保留 Session 未完成/取消原因；不生成假失败 Turn |
| ramp/hold 内用户取消 | 中断等待与连接任务，完成资源释放，可靠保留已 admitted/active 的部分事实 |
| pending/writer 过载或故障 | Run 失败；保存已提交结果，不能只给低吞吐后宣称负载成功 |
| 数据不足，未完成保持 | 保存 source/终止原因与实际覆盖时长；完整 hold 窗口 unavailable，capacity 为 indeterminate |
| hold 已结束，drain 中失败/取消 | 已可计算的窗口指标仍保留；execution 与 validity 体现失败/取消，不能把整个试验判通过 |

timer 必须在正常结束、取消、异常及重复取消下都撤销，关闭后不能继续释放许可或唤醒下一次 Trial。retry 不绕过同一 gate，也不能在截止后重新开始。取消不依赖 Hook。

本次不新增全局 drain timeout；使用已有 runtime 取消和请求 timeout 语义。若后续需要排空超时，应作为独立可见的终止条件设计，不能悄悄截断慢请求以降低 P99。

## 5. 正式统计方案

### 5.1 新增 hold，不改既有窗口定义

- `overall` 继续反映全程事实。
- 新增 `hold`，精确覆盖 `[hold_start_ns, hold_end_ns)`。
- `steady_occupancy` 继续表示固定并发阈值的最长连续占用段；不是 hold 别名。
- `last30s`、`drop_first_20pct`、`steady_strip_10pct` 保持原定义。
- 未配置 load：hold 为 unavailable，原因 `load_not_configured`。
- ramp 尚未结束就终止：`hold_not_started`；进入 hold 但没有完成完整发压时长：`hold_incomplete`。
- 保存 `hold_observed_duration_s` 及终止原因作为诊断。不能用较短实际段填进完整 H 秒窗口，也不能因为 drain 拖过 hold_end 就谎称完成保持。

最终是否可用以实际 offering 覆盖与终止事实为依据；服务端错误不自动删除已观测窗口，负载有效性和执行终态另行判断。所有 unavailable 保留原因，不填零。

### 5.2 保持三种统计归属

| 指标 | 归属规则 |
| --- | --- |
| TTFT、TPOT、ITL、E2E 分布 | 沿用窗口内 `request_ns` 开始的最终 Turn cohort；drain 才完成的请求仍回到其开始窗口，按既有成功/availability 规则聚合 |
| 窗口完成 RPS | 窗口内 `response_completed_ns` 的成功请求数 / H；区分请求开始数与完成数 |
| 服务端 usage token 吞吐 | 沿用既有完成归属合同；usage 缺失保持未知，不能声称逐 token 在窗口内实测 |
| 实际并发 | 对窗口内活动区间积分 / H，使用时间加权均值，不用采样点平均 |
| 客户端 scheduler lag / queue delay | 分别来自 target→offered、offered→admitted，保持与传输延迟分开 |
| 跨界证据 | 记录 ramp 带入完成、hold 带出完成、hold offered 但 drain 才 admitted 的数量，避免隐藏边界处慢请求 |

请求级 TTFT/TPOT/ITL/E2E 的公式、单位、原始 bytes 接收时间戳不变。新窗口的样本集合会不同，旧 overall 与新 hold 的数值不能直接作为同口径性能前后对照。

分布由现有 DuckDB 从原始有效样本重算。不能平均各 10 秒桶的 P99，也不能用请求 ITL 均值的 P99 代替全部有效 ITL 间隔分布。

### 5.3 SLO 与容量有效性必须一起改

当前 `plugins/metrics/standard/validity.py:56–57` 对带 `ramp_duration_s` 的 profile 无条件加 `nonstationary_load`；这是本次必改点，不能只增加图表。

计划规则：

1. 配置 load 时，容量搜索的 SLO 与 validity 必须使用 `hold`；省略时在配置解析阶段明确规范化为 hold，并保存规范化结果。显式指定其他窗口用于容量搜索则拒绝；不发生运行期窗口回退。
2. 未配置 load 时，既有窗口选择规则继续有效。普通报表仍可同时查看所有窗口，不因容量搜索选择而删除数据。
3. hold 内目标并发为 C、目标速率为 R。只要边界完整，不能仅因此前有 ramp 就判 nonstationary；对覆盖 ramp 的窗口仍不得声称恒定负载。
4. 校验 hold 的完整时长、有效样本、请求/会话覆盖、scheduler lag、admission 压力及协议/工具故障。既有阈值不放宽。
5. Poisson/Gamma 的 `R × H` 是期望数量，实际数量随机波动。报告区分期望与实测；容差仍是用户预先指定的实验要求，不把有限随机差额叫作已确认“丢请求”。测试使用固定 seed，并覆盖小样本不能建立容量结论。
6. 达不到输入负载、客户端限流/延迟、数据不足、hold 不完整或缺失证据，容量点为 indeterminate；只有负载有效的 SLO 失败才可更新服务容量失败上界。
7. hold offered 但 drain 才 admitted 的请求不能只靠全程最终完成来证明 hold 合格；必须检查窗口内 admission 及其等待证据。

所选 Metrics Plugin 必须在 `validate_metrics()` 阶段声明 hold 窗口及所需指标；缺失时在资源创建前拒绝，不由公共 Host 或前端补造一套统计。

GuideLLM 扫描若配置 load，同步、throughput 和插值点均使用正式 hold 结果；插值基线只读取 `hold/workload_rps.value`。未配置 load 时使用原定 overall。窗口由计划预先选定，缺失或不可用就失败，不尝试另一个窗口；可用零值继续保留。

## 6. 事实、存储与展示

### 6.1 数据链

| 层 | 具体改动 |
| --- | --- |
| `contracts/facts.py` | 新增冻结的 RampHoldPlan 并嵌入 LoadProfile；移除旧 ramp 字段；TrialSchedulingFact 保存实际 stop/覆盖证据 |
| `contracts/scheduler.py` | TrialPlan 验证派生 duration 与 load 一致；保留现有领域层级、Attempt gate 与 lease 公开合同 |
| `pipeline/scheduling` | 一处解析、一处并发增长 timer、一处 RateClock 积分实现；四个插件只组装策略 |
| `pipeline/execution/trials.py` | load 在 Selector 默认 stop 解析前完成；保存规范化计划，避免重新读 Scheduler 原始字典 |
| `Metrics` | hold 窗口、跨界诊断、validity 与选窗；正式公式只在这里计算 |
| `Saver / SQLite` | 保存同源计划与时钟/终态事实、窗口和指标，保持单 writer/批事务/flush |
| `archive / ResultReader` | 同一事实封存并读取，SQLite 与 Parquet 路由都理解新版本 |
| `Exporter / app / frontend` | 通过 Reader 展示 load、hold/overall、负载差距、终止原因；前端不重算正式指标 |

### 6.2 运行中展示需要真实起点

Trial 创建或 `trial.started_at` 不等于公共调度时钟 t0，不能拿它画正式 ramp 边界。若要在运行中显示目标曲线，增加一条低频、不可变的 `LoadStartedFact(trial_id, started_ns)`，在公共调度实际启动时产生一次，沿 Metrics→Saver 的现有可靠队列持久化。

LoadProfile 已保存 D/H/目标值，Reader 可据同一个 t0 派生计划边界；不逐毫秒保存目标采样。最终 TrialSchedulingFact 的 offering_started_ns 必须与该起点相等，收尾校验不一致即失败。启动事实不依赖可丢弃 Hook，不在收流路径同步等待数据库。

每 Trial 的额外持久状态应为常数级。不开第三条队列，不保存请求正文，不把阶段做成新的 Run/Trial/Session/Turn 层级。新增的启动事实和公共契约计入核心行数。

### 6.3 结果展示最小集合

1. 当前阶段、计划 ramp/hold 时长、实际保持覆盖、排空时长与结束原因。
2. 目标并发/到达率曲线，与实际 offered/admitted/completed、in-flight 放在同一时间轴。
3. overall 与 hold 的 TTFT、TPOT/ITL、E2E、完成 RPS、输出 token 吞吐和样本数并排显示。
4. 客户端等待、调度滞后、过载、deferred admission、SLO 与 validity 的原因可见。

首输出前与输出中在途只复用已经可靠保存的请求/输出时序证据；缺少相关观测时显示未知，不为了画图在每个 token 增加事件。界面称“首输出前在途”，不宣称为 GPU prefill 并发。服务端实际 queue/prefill/decode 仍属于关联诊断。

现有 10 秒 timeline 桶继续作为趋势展示；hold 精确聚合直接使用事实，不用被边界切开的桶近似拼接。阶段切线来自 LoadProfile+t0。

### 6.4 版本与删除清单

基线 SQLite schema 为 20，measurement contract 为 `standard-window-v11`。本次改变负载事实和统计窗口，发布时两者递增；若实施基线未变化，对应为 schema 21、`standard-window-v12`。SQLite、Parquet、Reader、测试 fixture 同步更新，旧 schema 直接拒绝，不做 migration。

最终删除：

- `scheduler.plateau`、`parse_plateau()`、plateau 阈值/pressure deadline 逻辑和专属终止原因；新 hold 从计划边界开始，明确放弃“到 95% 后才计时”语义。
- `arrival_ramp`、`ramp_duration_s`、`ramp_end_multiplier` 及起点倍率解析；新 request/session rate 统一表示终点目标。
- GuideLLM 独立的 `rampup_duration` 配置/LoadProfile 字段、只展开启动请求的 startup clock，以及 constant-only 的特殊 ramp 计算路径。GuideLLM 保留试验序列与速率插值能力，改为消费同一 load 计划。
- 旧参数示例和测试；文档中的现行用法同步替换。历史研究证据可保留并明确标注历史，不能继续作为可执行配置指南。

不配置 load 的普通固定并发、固定速率、Session 数停止、总 duration 停止与 Trace 回放都是仍有明确用途的能力，保留它们不意味着为旧 ramp 接口提供 fallback。`metrics.steady` 是独立的占用窗口选择，保留原语义。

## 7. 影响与风险控制

| 维度 | 影响及控制 |
| --- | --- |
| 测量准确性 | 新窗口及边界增加可比性；必须覆盖迟到完成、失败、取消、usage 缺失、重试和跨界请求，不能筛掉慢请求 |
| 性能数值 | ramp 会改变启动瞬态、P/D 混合及缓存历史，TTFT 或吞吐变化不等于底层执行器优化；比较时固定 ramp/hold 与 workload |
| CPU | 无 load 保持无 ramp timer；有 load 每 Trial 一个 timer，回调合并过期增长。许可释放总量与 C 有关，极短坡道/极大 C 需测回调与唤醒开销 |
| RSS/正文 | worker/ready/pending 不增大，维持原工作集约束；爬坡期间仍可能保留最终容量范围内的 ready 正文，不能声称正文内存随即时 C(t)同比缩小 |
| 尾延迟 | 平滑准入可降低启动尖峰，但服务过载和补追过期目标仍会积压；必须保留尾部和负载履约证据 |
| 并发语义 | Semaphore 总许可增长和 lease 归还两类 release 必须分别核对；取消不能漏归还，也不能额外开放超过目标的许可 |
| 容量搜索 | 从全程改为正式 hold 比较，需明确发布行为变化；无效点不能更新上下界 |
| 数据与扩展 | 新事实需纵向更新 contracts/runtime/metrics/schema/reader；不向具体插件暴露 Metrics 或 runtime 内部状态 |

实现前先查看已有 asyncio、DuckDB、PyArrow、NumPy 能力，不新增依赖。按 TypeSafe skill 的边界，智能判断仅可用于未来离线解释压测意图/诊断候选；本方案的时钟、许可、分母和 SLO 全部确定性实现，不接入 AI 服务。

## 8. 实施里程碑与完成条件

按依赖顺序实施；每个里程碑都保留可运行路径。以下是任务切分，不代表创建 PR 或提交授权。

| 里程碑 | 交付范围 | 完成条件 |
| --- | --- | --- |
| M1：最小端到端 | `turn-closed-loop` 的 load、公共并发许可增长、typed 起点/计划/终态、SQLite/Reader、hold 聚合和 Console | 短请求 fixture 中并发不提前补满；完成 ramp+hold+drain；结果独立读取可复核；取消与 writer 故障保留事实 |
| M2：四模式与扫描统一 | turn 开环积分时钟；两个 Session 模式；retry/repetition/sweep/GuideLLM；hold validity 和 SLO 选窗 | 四种模式的负载轴、停止、跨界与搜索边界均有 mock 测试；所有旧升压入口删除 |
| M3：产品与存储闭环 | HTML/Workbench、运行中真实 t0、目标/实际曲线、双窗口；Parquet/Reader 契约；文档示例 | 运行中与最终结果同源；精确窗口不依赖 timeline 桶；旧 schema 拒绝；可执行示例通过 |
| M4：回归与性能验收 | 完整测试、真实服务条件允许时的 E2E、固定环境版本对照 | 下列功能清单满足；性能按既有门槛交付全部结果，环境不足时明确未验收 |

新旧入口的并存只允许作为未完成实现过程中的工作状态；最终交付必须完成删除清单，不能以兼容层结束。M1 跑通后再扩大模式，不能先拆掉现有调度执行链。

### 8.1 必需的行为测试

| 范围 | 关键用例 |
| --- | --- |
| 严格解析 | load/stop 互斥、未知键、负值/NaN/Inf/布尔值、D=0、H>86400、Trace 拒绝、耗尽策略 |
| 并发曲线 | C=1、D=0、普通升压、极短请求持续补位、timer 迟到合并、许可不超过 C、结束后无 timer 残留 |
| 时钟 | 从零强度首个目标、跨 ramp 边界积分、constant/Poisson/Gamma seed、早醒复查、迟到不重设目标 |
| 执行与取消 | ramp/hold/等待准入/drain 四处取消、重复取消、retry 临界点、多轮未执行 Turn 不入库、release/close exactly once |
| 容量与过载 | pending 满、Metrics/Saver writer 故障、数据不足、实际施压不足、hold 不完整、非单调/无效搜索点不更新边界 |
| 指标 | 起点恰等边界、ramp 请求 hold 完成、hold 请求 drain 完成、hold offer drain 准入、非流式与 usage 缺失、成功/失败/取消样本分母 |
| 持久化读取 | 新启动事实身份与时钟一致、取消后部分结果、SQLite/Parquet 同源、旧版本拒绝、Reader 到 Exporter 的 hold 可读性 |
| UI/报告 | 缺失窗口显示原因、默认选窗来自规范化计划、切换 Trial 不串时钟、目标曲线与实际压力单位一致 |

Scheduler 测试使用 mock SessionRunner 和受控时钟，不耦合 HTTP/数据库，也不以本机毫秒调度精度验证数学公式。HTTP、存储及报告在独立集成层验证。测试覆盖行为与边界，不逐行复刻实现。

### 8.2 仓库回归

实施后执行 `uv lock --check`、完整 `uv run pytest`，并检查核心代码统计、旧接口残留与 warning。改动公共请求准备/Executor 生命周期才启用对应 ≥90% 语句/分支综合覆盖要求；若实际触及 Rust，补齐 workspace debug/release test、fmt、clippy。真实模型 E2E 仅在服务与数据集前置条件具备时启用。

参考检查路径：`tests/scheduler/`、`tests/pipeline/test_sweep_capacity.py`、`tests/metrics/`、`tests/saver/`、Exporter 和 frontend 测试。修改 docs/config 示例应同步调整现有用例，不留过时参数的“成功兼容”测试。

### 8.3 性能验收设计

把两个问题分开验证：

1. **机制开销**：改动前后使用相同固定负载和统计口径，检查无 load 的路径是否增加 CPU/RSS、调度滞后和 TTFT/ITL 尾部；配置 load 后验证实际准入曲线。不能拿不同负载形状的吞吐差证明代码性能改善。
2. **业务效果**：同一候选版本、同一模型、输入/输出分布、缓存策略和目标负载，对比瞬时升压与 60 秒 ramp。两组都选择相同长度的 hold 并记录完整前史，评价首输出前在途、输出中在途、queue、TTFT/ITL/E2E 和 goodput。

使用固定、空闲的压测机；冻结版本、轮数与顺序，保存每轮全部报告、错误和配置。业务对照建议预先固定三组配对轮次，并轮换顺序，避免只取最好一次；既有严格客户端性能入口按仓库规则完整执行一次，不反复跑到通过。

性能失败先交付失败结论，只有新可证伪假设才追加对应对照。当前开发机 C1000 既有问题遵循 [已有记录](c1000-latency-issue-2026-10-21.md)，不借本次改动重启无关内核排查；缺少合适环境则标记性能未验收。

## 9. 本轮交付与实施起点

本轮完成：固定配置方案、两种负载曲线、准入实现方法、hold/跨界统计、SLO 与 validity 联动、取消和排空、版本删除清单、按依赖的实施里程碑与验收条件。没有实施代码，也没有运行性能验收。

实施应从 M1 开始：先做 **单轮闭环 1→C 的真正并发爬坡 + 固定 hold + 可独立读取的正式结果**，确认端到端正确后再覆盖开环、多轮、扫描与展示。

依据：[主调研](research/ramp-hold-load-models-2026-10-22.md)、[思博伦资料](research/spirent-load-profiles-2026-10-22.md)、[同类工具资料](research/load-tools-ramp-hold-2026-10-22.md)。成熟模式来源包括 [Gatling 的 open/closed injection](https://docs.gatling.io/concepts/injection/)、[k6 两类模型](https://grafana.com/docs/k6/latest/using-k6/scenarios/concepts/open-vs-closed/)、[AIPerf ramp](https://docs.nvidia.com/aiperf/tutorials/load-patterns-scheduling/gradual-ramping)。本文的 API、起点、窗口与删除清单是针对本项目的设计选择，外部工具不替它们背书。
