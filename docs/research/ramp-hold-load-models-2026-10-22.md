# 爬坡、持续施压与统计窗口：本工具现状及成熟打流工具调研

调研日期：2026-10-22。仓库核查基线：`d43f7485`。本轮只增加调研文档，不修改生产代码、配置契约或指标公式。

本文是实施前的历史快照。当前接口与示例以[爬坡持续施压指南](../steady-state-pressure.md)为准，实施状态见[验证记录](../ramp-hold-validation-2026-10-22.md)。

## 1. 直接回答：当前能做什么

**当前部分支持：开环可以按指定时间逐渐提高请求到达率，然后保持；普通闭环尚没有通用的“并发目标随时间爬坡，再保持指定时长”的配置。**

已有能力分散在三条路径，不能把它们理解成同一种 ramp：

| 路径 | 当前行为 | 是否满足需求 |
| --- | --- | --- |
| `turn-open-loop` / `session-open-loop` 的 `arrival_ramp` | 初始到达率在 D 秒内线性变为初始值的 M 倍，之后保持该值 | 满足“到达率爬坡 → 保持”，不保证实际并发按同一曲线增加 |
| `turn-closed-loop` / `session-closed-loop` 的 `plateau` | 仍尽快补满闭环并发；第一次达到并发阈值后再发压 `pressure_s` 秒 | 满足“达到占用阈值后继续打压”，不提供受控的启动爬坡 |
| `sweep.kind: guidellm` 的 `rampup_duration` | throughput 基线展开启动请求；constant 插值步从零提高到达率；Poisson 插值步不使用这个参数 | 是扫描流程内的特定行为，不是任意一次闭环压测的通用 ramp-hold 接口 |
| `sweep.values` / 自适应搜索 | 每个点是一个独立、严格串行的 Trial | 用来比较或找容量，不是在同一个 Trial 中连续爬坡 |
| `trace-timeline` / `trace-causal` | 按已有时间与依赖证据重放 | 有生产轨迹时更接近真实业务；不等同于人为定义的梯形负载 |

源码证据：

- [`turn-open-loop` 设置与 LoadProfile](../../perf_benchmark/plugins/scheduler/turn_open_loop/__init__.py)：`_validate()`、`trial_plan()`，特别是 33–42、87–108 行。
- [`turn-closed-loop`](../../perf_benchmark/plugins/scheduler/turn_closed_loop/__init__.py)：`_validate()` 只接受该模式的并发及公共设置；没有并发 ramp 参数。
- [公共调度机制](../../perf_benchmark/pipeline/scheduling/mechanics.py)：`parse_common_settings()`、`RateClock`、`StandardTurnStrategy.note_inflight()`。
- [GuideLLM 路径](../../perf_benchmark/plugins/scheduler/turn_open_loop/guidellm.py)：`plan_for_step()`、`GuidellmBaselineStrategy`。
- 已有说明：[稳态压力](../steady-state-pressure.md)、[GuideLLM rampup](../guidellm-prefetch-rampup.md)、[生产 Trace](../production-traces.md)。

### 1.1 当前可用的“到达率爬坡 60 秒，再保持 300 秒”

以下是**现有配置的 Scheduler 片段**，可替换完整配置中的 `pipeline.scheduler`；不是一个独立可运行的完整配置文件。

```yaml
pipeline:
  scheduler:
    plugin: turn-open-loop
    settings:
      request_rate: 2
      arrival_distribution: poisson
      arrival_ramp:
        duration_s: 60
        end_multiplier: 10
      max_pending_requests: 256
      max_concurrency: 128
      stop:
        duration_s: 360
      on_exhausted: cycle
```

含义：从平均 2 req/s，在前 60 秒线性提高到平均 20 req/s，之后维持 20 req/s，360 秒到期停止新发压。已发请求还需要排空，因此整个 Trial 墙钟可以超过 360 秒。`128` 和 `256` 是示例保护上限，不是已经校准过的推荐值。Poisson 表示随机到达；它只是一个业务模型假设，不能替代生产流量证据。

这里的 `request_rate` 是**坡道起点**，不是终点。单轮模式下 λ(t) 为：

```text
0 <= t < 60:  λ(t) = 2 × [1 + (10 - 1) × t/60]
t >= 60:      λ(t) = 20
```

`stop.duration_s` 包含爬坡，故总发压时间是 60 + 300。若先耗尽可用数据、发生过载、失败或取消，则不能声称完成了 300 秒保持。`cycle` 还需结合输入复用、前缀缓存和 cache-salt 语义选择，避免因反复发送同一内容把缓存命中误当作服务能力提升。

`max_concurrency` 在开环中只是准入上限，不会把开环自动变成“维持 128 个请求”。达到上限后会有客户端等待；pending 满时会失败。需要同时看排队和未达负载证据。

### 1.2 plateau 的真实边界

当时的 `examples/steady-plateau.yaml` 展示旧闭环配置，现已由[统一 load 示例](../../examples/ramp-hold.yaml)替代。实现从 `in_flight >= ceil(min_ratio × target_concurrency)` 首次成立时开始计时，默认比例 0.95，期间占用下降不重置计时。它控制继续发压多久，不承诺期间每一刻都达到目标占用，更不证明吞吐、TTFT 或服务端队列已经稳定。

普通开环没有 `target_concurrency`。即使设置 `max_concurrency`，加 `plateau` 仍会在创建策略时拒绝。不能把两段现有参数直接拼在一起得到新的负载模型。

### 1.3 GuideLLM 启动展开不等于动态并发目标

源码当前为 throughput 基线前 C+1 次 offer 使用速率 C/D 的启动时钟，首个目标在 t0，后续间隔 D/C，第 C+1 个目标在 t0+D。随后仅受并发和公共资源限制。**它没有在每个时刻把允许的 active 上限设为 C(t)。** 短请求在爬坡过程中可能已完成，启动发放节奏并不保证实际并发恰好等于指定爬坡曲线。

已有 GuideLLM 文档把前 C 个目标描述为 `D × index/C`，对 index 起点不够清楚；本报告采用当前源码的 t0、D/C、…、D。这个差别不影响“它是启动展开，不是完整动态并发控制”的结论。

## 2. “都卡在 P”应怎样理解

以下按 P 指 prefill / 首输出前阶段理解。

启动瞬间放入 C 个长输入请求，确实可能形成首输出前请求大量堆积的瞬态；逐步发放能降低这种启动冲击，让一部分请求进入 decode 后再接纳更多请求。

但有三条边界：

1. **爬坡只能改变到达过程，不能修复目标负载超过服务能力。** 若保持阶段输入 token/s 长期超过可持续 prefill 能力，队列仍会持续增长。应把这种情况报告为该业务条件下的过载。
2. **客户端“请求已发、尚未见首输出”不等于 GPU 正在 prefill。** 其中可能包含服务端队列、网络、调度、实际 prefill、首输出传回等时间。没有服务端关联证据时，不能把 TTFT 整段宣称为 GPU prefill 时间。
3. **请求数不足以描述 LLM 工作量。** 同样 20 req/s，512 与 16K 输入、短输出与长输出、缓存命中率不同，会形成完全不同的 P/D 压力。需固定或记录输入/输出长度、缓存语义、streaming、模型与服务配置。

在有限均值、队列稳定且统计边界一致的条件下，Little 定律给出平均在途数约等于到达率 × 平均系统时延。它解释了为何固定 req/s 下实际并发随服务变慢而增加；不是设置并发目标和到达率目标可以相互替代的证明。系统正在积压时，也不能用这个稳态关系推定容量。

因此应明确本次想测的是哪一种：

| 目的 | 合适的控制量 | 应怎样读结论 |
| --- | --- | --- |
| 固定数量用户/请求持续工作，观察 P/D 混合 | 随时间变化的闭环并发目标 C(t) | 用户完成后才继续，吞吐会随服务变慢下降 |
| 外部业务流量逐渐增长 | 开环到达率 λ(t)，必要时另加明确的保护上限 | 必须报告客户端落后、排队、未发出的负载与超时 |
| 重现真实业务的突发、对话及因果关系 | 时间轨迹与 Session/Turn 依赖 | 同时评估轨迹覆盖与回放误差 |
| 验证突发承载能力 | 有意保留 step/burst | 突然压满也是有效场景，只是不应作为所有业务压测的默认假设 |

## 3. 思博伦最值得借鉴的设计

详细资料与历史版本边界见 [思博伦调研附录](spirent-load-profiles-2026-10-22.md)。应先区分 **TestCenter 的网络帧流量** 与 **Avalanche 的应用用户、连接和事务负载**。后者更接近 LLM 请求/会话，不能直接把网络 line rate 或帧损失定义搬过来。

建议学习的是三件事：

- **负载轴和时间曲线分开。** 先说明用户数、连接数、每秒新连接或每秒事务，再说明从何时、以什么斜率增加、保持多久、如何退出。
- **目标、实现值、设备表现分开。** 目标流量、实际发出、实际接收/成功、失败与超时，各有事实和分母，不能用一个“吞吐”掩盖没有施加到目标负载。
- **容量搜索和一次持续发压分开。** 搜索负责选下一个点；一个点内部仍有自己的启动、稳定测量和收尾过程。不能把一条升压曲线的不同时间片直接当成相互独立的容量实验。

商业工具公开文档能确认的是功能、参数、统计字段及部分公开自动化接口；不能据此声称已掌握内部调度器、定时器精度或直方图算法。附录对这些未知项单独说明。

## 4. 其他成熟工具如何处理

详见 [通用压测与 AIPerf 调研附录](load-tools-ramp-hold-2026-10-22.md)，其中给出逐项官方来源。下表用于建立语义对应，不代表各产品的计时与汇总公式完全一致。

| 工具 | 负载设计 | 对本项目的启发 |
| --- | --- | --- |
| Grafana k6 | 分别提供 ramping-vus 与 ramping-arrival-rate；预分配/最大 VU、graceful stop 及 dropped iterations 有独立语义 | 动态并发与动态到达率必须分开；请求没有按计划生成也要可见 |
| Gatling | 明确 open / closed workload；在各自模型下组合 ramp 与 constant；减少用户数时等待已有用户完成 | 不用强行取消来画出好看的降压曲线；Session 数和请求数不能混称 |
| Locust | LoadTestShape 按时间给用户数、spawn rate；用户任务及 wait time 形成业务行为 | “多少用户”与“每秒增加多少用户”是两个参数；wait time 会影响请求率 |
| NVIDIA Perf Analyzer | 在独立负载点中使用时间/请求数测量窗口，并以有次数上限的稳定性判定重复测量 | 容量搜索、连续爬坡和统计稳定性是三个不同问题 |
| NVIDIA AIPerf | 明确提供 concurrency / request-rate ramp duration；warmup、profiling 和分时统计另有边界 | LLM 工具也应给通用单次 ramp-hold；有 ramp 不等于汇总已自动剔除 ramp |

### 4.1 TRex：学习负载轴与测量字段，不照搬业务模型

Cisco TRex ASTF 官方资料列出 `scheduler.rampup_sec`，在指定时间逐步增大负载；其 profile/multiplier 与连接流量有关，不能直接视为 LLM request concurrency。官方 API 分开列出 TX/RX 速率、累计计数和 latency histogram；部分展示平均值带平滑，读取这些字段时必须保留定义。[TRex ASTF](https://trex-tgn.cisco.com/trex/doc/trex_astf.html)、[统计 API](https://trex-tgn.cisco.com/trex/doc/cp_astf_docs/api/client_code.html)。

本次完整页面抓取遇到超时/证书链问题，以上仅采用检索返回的官方页面对应段落，不据此展开内部算法或声称做了实际 TRex 对照。

### 4.2 AIPerf 的“首 token 前并发限制”直接相关，但有代价

AIPerf 提供 `--prefill-concurrency`：在 streaming 下限制尚未获得首 token 的请求数，见首 token 后释放该槽位。它适合控制首输出前排队、构造受控 P/D 混合场景。但官方明确指出，等待这些槽位会形成闭环反馈及 coordinated omission；不能据此把更低 TTFT 当作同一开放业务到达负载下的提升。[AIPerf 官方说明](https://docs.nvidia.com/aiperf/tutorials/load-patterns-scheduling/prefill-concurrency-fine-grained-benchmarking-control)。

对本项目的建议：先把通用的并发/到达率 ramp-hold 与统计闭环完成；将这种 gate 作为以后明确命名的实验能力单独评估。其指标宜按可观测边界称为“首输出前在途数”；纯客户端不能证明 GPU prefill 占用。它不应成为默认隐藏排队的手段。

## 5. 怎样实现爬坡而不扭曲负载

本节是结合现有架构的建议，不是已经实现的能力。

### 5.1 并发爬坡：调整准入许可，而不是只慢慢启动 worker

对于线性上升，目标可以表达为：

```text
C(t) = C_start + (C_end - C_start) × min(t / T_ramp, 1)
```

实际许可必须有确定的整数化规则。新增负载只有在 active 小于当前许可时才能准入，已有请求完成后按当前许可补位。只在初始 C 个请求之间 sleep，不能保证短请求、多轮会话和重试条件下仍符合 C(t)。

降压时先减少新准入，等待存量完成；若 active 暂时大于目标，报告偏差。只有显式的取消场景才中断已有请求，保留取消事实和对尾延迟的影响。不要为了目标曲线整齐而取消慢请求。

Session 模式还必须分清 `max_active_sessions` 和 `max_concurrency`：用户会话占用与 active Attempt 占用不是一回事。需要明确本次 ramp 的轴，不能同时含糊改变两个上限。

### 5.2 到达率爬坡：用积分负载求绝对时刻

令累计目标工作量 Λ(t) = ∫λ(s)ds。恒定节拍可以令 Λ(t_n) 对应累计请求序号；Poisson 可以先在单位速率下生成指数间隔，再映射到 Λ 时间。这样跨 ramp 结束边界时不会丢掉已累计的负载面积。

本项目 `RateClock.interval_ns()` 已按积分线性速率求解，支持上升与下降；随机数按 seed 重现。`arrive()` 累计绝对目标时刻并记录 late arrival，没有因为客户端落后就把整个目标重设为“现在”。这是现有可复用机制，不需要再引入另一套调度引擎。

有一个应明确的策略问题：若落后很多，保持绝对目标会让多个过期目标在实际发送端接近出现。应把 lateness、排队及负载有效性显示出来；若以后提供丢弃迟到目标或禁止追赶的策略，必须显式定义、保存未施加的负载，不能静默改变输入曲线。

当前 [`docs/architecture.md`](../architecture.md) 的相关文字仍同时包含“客户端落后时重新整形、不突发追赶”的说法，与当前 `RateClock.arrive()` 和绝对目标测试不一致。此处以当前源码和测试为准；文档口径需在后续整理时统一，本轮没有修改执行行为。

### 5.3 保持时间从哪里开始，应由合同决定

建议区分：

| 时间边界 | 意义 |
| --- | --- |
| warmup | 可选的资源/模型预热；必须注明对缓存和连接状态的影响 |
| ramp | 按预先定义的目标曲线上升 |
| settle | 到目标后允许系统过渡的可选时段；时长预先声明，不能看到结果差就临时延长 |
| measure / hold | 在目标负载下正式测量；保持时长单独表达 |
| ramp-down | 若需要，显式降低目标负载；仍然是发压过程 |
| drain | 不再产生新负载，等待存量收尾；与 ramp-down 分开 |

最小闭环只需完成 ramp → hold → drain。不要为了支持这个需求先建通用 workflow engine。warmup/settle/复杂波形可以按已验证需求增加。

“曲线在 60 秒到达目标”与“实际占用达标后再保持 300 秒”是两种不同停止条件。前者是可重现的计划时间；后者可能永远不达标，需要硬上限及 `target_not_reached` 等证据。无论选哪一种，都不能用请求最终完成时间倒推出“当时已稳态”。

## 6. 统计怎么做：应保留全程与正式保持两套视图

### 6.1 当前窗口不能直接代替计划保持窗口

现有 [`measurement_windows()`](../../perf_benchmark/plugins/metrics/standard/windows.py) 提供 overall、last30s、drop_first_20pct、steady_occupancy、steady_strip_10pct。`steady_occupancy` 从实际占用曲线选出超过固定阈值的最长连续段。

这意味着：

- 普通开环即使设了 `max_concurrency`，仍因没有 `target_concurrency` 而使该窗口 unavailable。
- 95% 占用只能证明占用达到阈值，不证明到达率、队列、时延或资源消耗稳定。
- 最长连续段可能比计划 hold 短，也可能延伸到排空初期；不是预先定义的测量区间。
- 按比例删除前 20% 不能保证恰好删掉 ramp；不同 ramp/hold 时长会产生不同偏差。

因此建议保留现有全程视图，同时增加具有真实计划/实际边界证据的 hold 视图。不要改名复用旧窗口后静默改变定义。

### 6.2 三种归属需要分别明确

现有 [`WindowCalculations._window_points()`](../../perf_benchmark/plugins/metrics/standard/window_calculations.py) 已分别用 `offered_ns`、`request_ns`、`response_completed_ns` 判断进入窗口，并统计跨窗口完成。这个边界值得保留，不能统一按结束时间过滤所有指标。

| 问题 | 合适的时间归属 | 跨边界处理 |
| --- | --- | --- |
| 计划施加了多少负载、客户端漏了多少 | planned target、offered、admitted 分别计数 | 保存迟到和未施加证据，不凭空创建未执行 Turn 结果 |
| hold 内启动请求的 TTFT、TPOT、E2E 是多少 | 请求开始在 `[hold_start, hold_end)` 的 cohort | 允许在 drain 得到最终结果；未完成、失败、取消都保留，不只选快速完成者 |
| 这 300 秒实际完成了多少请求/多少 token | 完成事件落在窗口内；token 若只能由最终 usage 确认，按既定契约归属 | 列出 ramp 请求带入、hold 请求带出；不要和启动 cohort 的吞吐混用 |
| 用户从业务到达起等了多久 | 另算 planned/offered 到完成的等待相关指标 | TTFT/E2E 原始传输计时不变，客户端等待单列 |

不能把“hold 内启动，drain 后才完成的全部成功数”直接除以 hold 秒数，然后称为“这段时间实际完成吞吐”；这会把窗口后的完成算进来。若产品需要这个 cohort 指标，必须另命名并同时报告 drain。

也不能为了排除 ramp，把 ramp 末尾发出、hold 内完成的请求从全部视图抹掉。它们真实消耗了 hold 的服务能力，应保留边界计数。

### 6.3 至少应有的统计量

| 类别 | 建议内容 | 防止什么误读 |
| --- | --- | --- |
| 负载履约 | 计划曲线、实际 offered/admitted/completed、目标到达面积、lateness、客户端 queue delay | 目标 100 req/s，实际只发出 20，却以低时延声称通过 |
| 并发 | 目标 C(t)、实际在途时间序列及时间加权均值、低于/高于目标的时长 | 用单个最大值宣称全程达到并发 |
| 请求结果 | succeeded/failed/cancelled、重试 Attempt 数、最终 Turn、source exhaustion、未施加负载原因 | 隐藏失败、重试和负载不完整 |
| 延迟 | TTFT/ITL/TPOT/E2E 的样本数、p50/p90/p95/p99、均值、最大值及 unavailable reason | 小样本 P99 或非流式假 TTFT |
| 吞吐 | 成功请求完成率、输入/输出 token 吞吐、窗口时长与归属 | 把目标到达率、完成率与 token 吞吐混为一谈 |
| SLO/goodput | TTFT、TPOT/E2E 等组合条件及合格数、比例和速率；同时看负载有效性 | 通过削减实际负载换取合格时延 |
| 诊断 | 首输出前在途、输出中在途；可用时关联服务端 queue/prefill/decode/KV/cache | 把客户端推定阶段当成服务端 GPU 事实 |
| 稳定性 | hold 内分时吞吐、时延、在途、排队趋势及误差 | 总平均掩盖队列持续增加 |

任何成功率、计数守恒或完成率对照都应使用相同实体：Session、Turn、Attempt 不混用。重试会使 Attempt 多于 Turn，未执行的 pending Turn 不应被制造成失败请求。

对闭环，只能声称“在这些用户/请求并发、行为和等待策略下”的结果。服务变慢会减少后续到达，这是模型的一部分。开放业务 SLO 应使用独立到达及其未达负载证据；不能靠闭环自限流规避 coordinated omission。

### 6.4 不能把各秒 P99 再平均成总 P99

总体分位数需要从对应窗口的原始有效样本或可合并分布重新计算，不能平均每秒/每桶的 P99；不同用户或桶的样本数也不能等权混合。ITL 还需保持原始事件间隔样本语义，不用请求平均 ITL 的分位数代替。

本项目已有 DuckDB、NumPy 和 PyArrow。分布、窗口裁剪和聚合优先复用现有 Metrics 后端，不增加自制分位数算法或另一个事实库。现有 [`Timeline`](../../perf_benchmark/plugins/metrics/standard/timeline.py) 是 10 秒桶，并允许迟到结果更新所属桶；产品若展示更细 hold 边界，不能只从跨边界桶汇总近似拼出正式结果。

## 7. 对本工具的实现建议与影响

### 7.1 建议的最小完整版本

1. 给普通闭环提供可直接使用的并发 ramp → hold → drain；先处理单轮，同时明确多轮的控制轴边界。
2. 保留现有开环积分时钟，让普通开环的“初始率、目标率、爬坡时长、保持时长”能清楚表达；确定与现有起点乘数语义的最终接口，不叠加含义重复的配置。
3. 同一个 Trial 保存负载阶段及计划/实际边界；沿现有 Metrics → Saver → SQLite → ResultReader 输出 hold 与 overall。阶段不是新的领域层级。
4. 报告并排展示目标曲线、实际 offered/admitted/completed、在途、首输出前/输出中占用，以及同一时间轴的 TTFT/输出吞吐/排队。
5. 容量搜索继续产生独立 Trial，每个点使用同样的 ramp/hold 规则及 validity；无效点保持 indeterminate，不更新已确认容量边界。

本轮未确定最终配置 API，未实施生产变更。上述顺序用于后续设计评审，避免先引入多段 DSL、通用控制器或复杂自适应稳定性判定。

### 7.2 架构边界

- Scheduler Plugin 解释负载策略，公共 `pipeline.scheduling` 负责时钟、许可、stop/drain 与有界队列。不要在各插件复制第二套 worker。
- ExecutionEngine 继续独占 Attempt prepare/execute/release、取消与资源生命周期；ramp-down 不绕过它取消 HTTP。
- Metrics 解释窗口、公式和 unavailable；Saver 可靠保存事实；Exporter/Workbench 只从 Reader 展示，不在前端重算另一套正式指标。
- 若增加阶段事实及新窗口，属于测量边界变更，应同步 typed contract、schema/版本、Reader、示例和行为测试。仓库要求旧 schema 直接拒绝，不加 migration 或兼容路径。
- Hook 可以后台观察阶段变化，不能承担准入控制、停止决策或正式测量事实的可靠交接。

### 7.3 预期影响与必须验证的风险

| 维度 | 预期变化与风险 |
| --- | --- |
| 准确性 | 显式区分 ramp/hold/drain，便于比较；同时引入跨窗口请求归属，必须防止丢慢请求和重复计数 |
| TTFT/ITL/TPOT | 公式和传输时间戳不变；样本所处负载不同，数值可能变化，不能直接和旧全程汇总比较 |
| SLO/容量 | 应评估 hold 下的履约和合格吞吐；爬坡时间不同会影响缓存、KV 和积压初态，须固定条件 |
| CPU | 每次准入计算当前许可或绝对目标应保持常数级；不每 token 调度，不为每请求创建独立周期任务 |
| 内存 | ramp 不成为额外预取理由；维持原 ready/pending 边界，记录阶段不复制正文 |
| 尾延迟 | 降低启动尖峰可能改善启动尾延迟；目标超载、追赶或切阶段积压仍会使尾延迟变差 |
| 取消 | ramp 等待、hold、drain 均应可取消；保留已准入事实，不把未执行对象持久化成失败 |
| 扩展性 | 负载轴与时序表达清楚后，可扩展阶梯、下降或 trace；无需为这些未来需求先拆掉现有可运行路径 |

### 7.4 TypeSafe 的适用边界

按仓库要求检查了 TypeSafe skill 和[官方编程模型](https://docs.typesafe.ai/concepts/system-one)。类型化智能判断可以用于离线解读用户描述：例如判断用户说的“逐步加用户”是并发用户还是独立到达流量，或给报告诊断候选打分。判断结果应带证据和不确定性，再由确定性配置校验收口。

**负载曲线、积分时钟、并发许可、SLO、百分位、JSON/SSE 解析和正式容量边界都应由确定性代码处理。** 这些问题没有需要智能判断替代的语义歧义。不得把 TypeSafe 请求放入发压热路径，亦不以它判定 P/D 真实执行状态。本需求当前没有必须引入 AI 服务的新依赖理由。

## 8. 验证记录与后续验收建议

### 本轮已做

- 在 `d43f7485` 上核查配置解析、负载计划、时钟、GuideLLM 启动策略及 Metrics 窗口源码。
- 执行 `uv run pytest -q tests/scheduler/test_load_models.py tests/scheduler/test_plateau.py tests/scheduler/test_guidellm_load.py`：**80 passed，1.15 秒，无 warning**。
- 用实际解析器验证第 1.1 节 Poisson ramp/hold 片段；LoadProfile 保留初始率 2、ramp 60 秒、终点乘数 10、总 duration 360。
- 验证普通闭环配置 `arrival_ramp` 被拒绝；普通开环配置 `plateau` 在策略构造时被拒绝。
- 对 constant `RateClock` 的 2→20 req/s、60 秒坡道验证积分目标：累计第 660 个间隔在 60 秒，第 680 个在 61 秒，第 1000 个在 77 秒；与坡道面积和后续恒定速率一致。实际请求首个目标在 t0，计数需注明这个起点。

没有执行真实模型服务压测、商业打流工具实测、完整测试套件或性能校准。因此本轮结论是**能力/代码及方法调研确认**，不声称已在真实服务上验证 P/D 混合改善或性能提升。

### 后续若实施，至少验收

1. 用可控 mock 固定首输出延迟和输出持续时间，对比瞬时升压与同目标 ramp；同时覆盖短请求在 ramp 内完成、重试和多轮 Session。
2. 核对 C(t)/λ(t) 的计划、实际准入、积压及每个边界；时间基准使用实际调度起点，准备和编译不得消耗发压预算。
3. 请求跨 ramp→hold→drain、失败、取消、非流式、usage 缺失和迟到写入均有结果；逐项验证分母和 unavailable。
4. 在客户端不足或目标服务超载时，必须显示未达负载/队列增长，不能只给“更好”的低延迟；无效容量点不更新搜索边界。
5. 对真实服务固定模型、长度分布、缓存、并发/到达率、hold 时长、轮数及机器；保存全部结果，对比首输出前占用、输出中占用、TTFT/ITL/E2E 尾延迟和客户端 CPU/RSS。
6. 相关行为测试、完整仓库要求及热路径性能验收按实际修改范围执行；未获得合适性能环境时明确写未验收，不调整门槛。

## 9. 建议取舍

本需求最值得学习的是成熟工具的**明确负载轴 + 明确时间曲线 + 可靠的分阶段统计**。当前可以先用到达率 ramp 验证业务负载形态；若目标就是“并发从少到多，再持续施压”，还需要给普通闭环补齐真正的动态并发准入及 hold 窗口。

爬坡、稳态保持、突发和容量搜索应作为不同的实验目的保留。任何模式都必须同时展示施加了多少负载、请求实际经历了什么、哪些统计可用，才能解释“P 阶段堆积是否消失”及其代价。
