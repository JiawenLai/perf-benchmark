# 成熟压测工具的爬坡、持续施压与统计设计

调研日期：2026-10-22。范围：k6、Gatling、Locust、NVIDIA AIPerf、NVIDIA Perf Analyzer。只使用官方文档及官方公开源码；本文不判断本仓库当前实现，仓库能力以主报告的源码核查为准。没有运行这些工具的性能对照。

## 1. 可以直接借鉴的共同模式

负载模型先决定“控制什么”，曲线再决定“这个量如何随时间变化”。动态并发和动态到达率需要分别表达，不能把二者都叫 ramp-up 后直接互换。k6 和 Gatling 都把开放到达模型与闭环并发模型分开。[k6 workload models](https://grafana.com/docs/k6/latest/using-k6/scenarios/concepts/open-vs-closed/)、[Gatling workload models](https://docs.gatling.io/testing-concepts/workload-models/)

| 控制量 | 典型行为 | 当服务变慢 | 对 LLM 的意义（本调研分析） |
| --- | --- | --- | --- |
| 活跃用户/会话/并发请求数 C(t) | 完成一个再补一个；按曲线增加可用并发 | 新请求到达通常随完成速度降低 | 适合固定在线用户或并发容量实验，需要明确 Session 与 Turn 的差别 |
| 外部请求/会话到达率 λ(t) | 到达时间独立于此前请求完成 | 在途数、排队或拒绝增加 | 更适合独立业务流量，能暴露过载后的等待 |
| 瞬间全部注入 | 一开始启动全部工作 | 启动瞬态尤其突出 | 是合法的突发测试；不能默认代表持续业务 |

对一次 ramp -> hold 测试，应把“注入曲线”和“统计窗口”分别建模。曲线控制渐进进入，窗口控制究竟评价启动瞬态还是平台稳态。以下工具并不都自动提供同一种稳态窗口，不能因为有 ramp 参数就宣称结果已经排除了 ramp。

## 2. k6：executor 明确区分并发与到达率

### 2.1 官方事实

- `ramping-vus` 用 `startVUs` 与 `stages[{duration,target}]` 控制活跃虚拟用户数。每个 VU 在允许时间内不断执行迭代；升压和降压可以串联。`gracefulRampDown` 规定降压时等待已有迭代完成的时间，设为零可能中断迭代。[Ramping VUs](https://grafana.com/docs/k6/latest/using-k6/scenarios/executors/ramping-vus/)
- `ramping-arrival-rate` 用相同的阶段形式控制单位时间开始的迭代数。rate 是“迭代开始率”，当一次迭代包含多个 HTTP 请求时，它不是逐 HTTP 请求的 RPS。开始时刻被分散到时间轴；有足够可用 VU 才能按目标开始。阶段终点维持与前段相同的 target 就形成 hold；`gracefulStop` 期间不再开始新迭代。[Ramping arrival rate](https://grafana.com/docs/k6/latest/using-k6/scenarios/executors/ramping-arrival-rate/)
- 到达率 executor 无空闲 VU 时记录 `dropped_iterations`。这个数字既可能由压测机配置不足导致，也可能由服务变慢、迭代占用 VU 太久导致；不能仅凭掉发判定服务端根因。[Dropped iterations](https://grafana.com/docs/k6/latest/using-k6/scenarios/concepts/dropped-iterations/)

### 2.2 统计与实现启发

官方指标区分 counter、gauge、rate、trend，trend 可计算分位数；tags 可以过滤指标并限制阈值评价范围。[Metrics](https://grafana.com/docs/k6/latest/using-k6/metrics/)、[Tags and groups](https://grafana.com/docs/k6/latest/using-k6/tags-and-groups/)

本项目可以借鉴“负载曲线拥有阶段身份，结果按阶段筛选”的表达，不需要复制 k6 的 VU 执行架构。具体到 LLM，报告必须写清 λ 的单位是 Session/s、Turn/s 还是 Attempt/s。失败重试会让它们不再相等。

## 3. Gatling：ramp 与 hold 是顺序组合的注入步骤

### 3.1 官方事实

Gatling 的同一 injection profile 中只组合相同模型类型的步骤。开放模型提供 `rampUsersPerSec(...).to(...).during(...)`、`constantUsersPerSec(...).during(...)`；闭环模型提供 `rampConcurrentUsers(...)`、`constantConcurrentUsers(...)`。官方文档直接给出“1 分钟爬到 100，然后持续 10 分钟”的两种模式。容量阶梯可用 `incrementUsersPerSec` 或 `incrementConcurrentUsers` 组合平台与过渡。闭环降并发不强行中断已经进入的用户，而是让其完成 scenario。[Injection](https://docs.gatling.io/concepts/injection/)

Gatling 强调：开放业务中的用户会在服务拥塞时继续到达。用闭环并发模拟这种业务，会因为响应变慢而自动减少注入，使测试评价了不同的业务行为。[Workload models](https://docs.gatling.io/testing-concepts/workload-models/)

### 3.2 对本项目的启发

将“顺序阶段”限制在同一种控制量，比任意可执行脚本更容易校验和复现。平台切换时保持请求生命期连续，尤其应保留上个阶段仍在运行的 LLM 解码请求。这可以形成 P/D 混合，但不能保证后端没有排队。

应区别“下一个注入步骤开始”和“上一个场景全部完成”：前者允许在途工作跨阶段，后者等同先 drain 再开始，负载历史完全不同。对照试验中的独立 Trial 与同一 Trial 内的多段曲线也有这个区别。

## 4. Locust：目标用户数 + 增减速率 + 时间函数

### 4.1 官方文档与源码事实

Locust `LoadTestShape.tick()` 返回目标用户数、spawn rate，以及可选的用户类别；返回 `None` 结束。官方示例以运行时间选择阶段，允许维持同一目标用户数形成平台。本文检索到的独立 shape 说明页为 2.18.1；相关运行行为另核实了 2.46.6 的官方公开源码，不能把旧说明页当作最新版本声明。[Custom load shapes 2.18.1](https://docs.locust.io/en/2.18.1/custom-load-shape.html)

2.46.6 `Runner.shape_worker()` 周期调用 `tick()`，目标变化时调用 `start(user_count,spawn_rate,...)`；`LocalRunner._start()` 通过 `UsersDispatcher` 计算应增减的用户，并调用 spawn/stop。`spawning_complete` 事件可触发统计 reset。停止用户是否允许当前任务继续，与 `stop_timeout` 配置有关。[locust.runners 2.46.6](https://docs.locust.io/en/2.46.6/_modules/locust/runners.html)

### 4.2 统计事实

2.46.6 的 `StatsEntry.extend()` 合并 worker 的次数、总时延和 `response_times` 计数字典；整体 percentile 从合并后的分布计算。`get_current_response_time_percentile()` 用缓存差分近似最近 10 秒；整体 `total_rps` 和当前窗口 RPS 是不同读数。[locust.stats 2.46.6](https://docs.locust.io/en/2.46.6/_modules/locust/stats.html)

`--reset-stats` 在完成 spawning 后重置统计，分布式运行要求 master 与 workers 一致设置；支持 CSV 历史输出。[Configuration 2.46.7](https://docs.locust.io/en/2.46.7/configuration.html)

### 4.3 对本项目的启发

“目标值”“实际达到值”“统计何时开始”应独立记录。不能用一次 reset 删除升压期间的正式请求事实；对本项目更合适的是保留事实后派生稳态视图。Locust 的当前窗口近似统计也说明实时图与最终权威结果需要明确区分。

## 5. NVIDIA AIPerf：最直接对应 LLM 的 ramp 与首 token gate

### 5.1 官方事实：ramp 完成后持续目标负载

检索页面标注 `Latest (v0.13.0)`；固定版本 URL 本轮访问未成功，以下按 2026-10-22 读取的官方页面陈述，不把它当成已验证安装版本或固定 commit。

AIPerf 分别提供 session concurrency、prefill concurrency、request rate 的 ramp duration。并发按时间间隔逐个增加；rate 默认按 0.1 秒更新并线性插值。ramp 完成后在该 phase 剩余时间维持目标值。rate series 允许分段线性曲线，首尾点以外维持首尾 QPS。[Gradual Ramping](https://docs.nvidia.com/aiperf/tutorials/load-patterns-scheduling/gradual-ramping)

因此，官方示例的 `--concurrency 500 --concurrency-ramp-duration 60 --benchmark-duration 300` 表达的是约 60 秒 ramp + 240 秒目标平台，总 profiling 时长 300 秒。若产品希望输入的是“平台持续 300 秒”，必须把字段语义写清楚，不能照搬名字后暗换分母。

### 5.2 官方事实：warmup 不等于 profiling 中的 ramp

AIPerf 独立 warmup 阶段支持请求数、session 数或时间停止条件，可有自己的并发、rate、分布、ramp。warmup 指标被丢弃，之后开始 profiling。[Warmup Phase Configuration](https://docs.nvidia.com/aiperf/tutorials/load-patterns-scheduling/warmup-phase-configuration)

CLI 的 `--slice-duration` 按固定时长窗口分别计算指标，便于观察随时间的变化。[Command Line Options](https://docs.nvidia.com/aiperf/reference/command-line-options)

本轮证据没有证明“profiling 自带的 ramp 数据必然自动从所有最终汇总剔除”。因此应明确区分独立 warmup、profiling ramp、profiling hold、drain，不能引用 warmup 的排除规则替代 profiling 的窗口规则。

### 5.3 官方事实：prefill gate 与重要限制

`--prefill-concurrency` 限制尚未收到首 token 的并发请求；收到首 token 释放 slot，需要 streaming。它与总 session concurrency 分开。官方明确说明这种 gate 会自我节流，存在 coordinated omission，准确模拟持续外部到达的时延应使用没有 prefill 限制的 open-loop。[Prefill Concurrency](https://docs.nvidia.com/aiperf/tutorials/load-patterns-scheduling/prefill-concurrency-fine-grained-benchmarking-control)

本调研判断：这个客户端可观测边界包含排队、网络及前端处理，不能宣称测得“GPU 正在执行 prefill 的个数”。限 gate 有助于研究受控 P/D 混合和长 prompt 的压力，但它改变了施加给服务的工作负载。不能以限 gate 后下降的 TTFT 证明相同开放业务量的容量改善。

## 6. NVIDIA Perf Analyzer：独立负载点与稳定测量窗口

### 6.1 官方事实

Perf Analyzer 提供固定时间窗口与至少收集指定请求数的计数窗口。吞吐按测量期间完成的请求数除以窗口秒数；区分 client latency 与 server 的 queue/compute/overhead。服务器指标的聚合各不相同：stable passes 中 GPU utilization/power 取平均，used memory 取最大值。[Measurements and metrics](https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/perf_analyzer/docs/measurements_metrics.html)

CLI 的并发/rate 范围用于逐负载点评价。稳定性检测比较最近三个测量的吞吐与时延变化，默认稳定百分比 10%，默认最多 10 次尝试；也可用指定 latency percentile 判断稳定。它是有上限的判定程序。[Perf Analyzer CLI](https://docs.nvidia.com/deeplearning/triton-inference-server/user-guide/docs/perf_analyzer/docs/cli.html)

### 6.2 对本项目的启发

独立负载点搜索和单次连续 ramp-hold 是不同实验：前者求容量曲线，后者观察负载历史与稳定性。自动稳定检测可以辅助标记，但应保存全部窗口、失败原因、最长等待和最终选定窗口，避免只保留表现最好的一个窗口。默认“10%/3窗口”不能直接作为本项目的准确性标准；LLM 长输出、队列积压和少量长尾会使均值稳定而尾部仍不稳定。

## 7. 面向本项目的统计建议（本调研设计建议，非外部产品声明）

### 7.1 分开三个维度

1. **负载阶段**：ramp、hold、ramp-down、drain，按固定绝对时间边界记录。
2. **请求所属阶段**：按预先选定的 admission/send 时间归属，用于评价进入某阶段的一组请求。跨阶段完成仍归原 cohort，末尾必须 drain 或保留未完成/取消事实。
3. **时间窗活动**：窗口内的开始、首 token、输出与完成事件，用于展示实时压力和按秒吞吐。它与 cohort latency 回答不同问题。

只有“完成时间落在 hold”会把 ramp 的请求混入，又丢掉 hold 末尾发出但之后才完成的慢请求。只有“首发时间在 hold”再除以全生命周期也会错配窗口吞吐。因此固定窗口吞吐和 hold cohort 端到端时延应分别展示，清楚写分母。

### 7.2 最小建议指标

| 类别 | 建议记录 | 防止的误解 |
| --- | --- | --- |
| 负载实现 | 目标 λ(t)/C(t)、实际 admission/send、lateness、client wait、pending、active | 配置目标误当实际负载 |
| 生命周期 | offered/admitted/completed/failed/cancelled，重试单列 | 只算成功请求造成幸存偏差 |
| 请求体验 | TTFT、E2E、ITL/TPOT 各自 availability、p50/p95/p99、样本数 | 非流式/非文本零值，少样本尾分位 |
| 服务产出 | 窗口完成 RPS、实测 output tokens/s、SLO goodput | 到达率误当完成吞吐，输出事件误当 token |
| 受压状态 | 发送后未首 token、已首 token 未完成、服务端 waiting/running/queue telemetry | 将客户端未首 token 数误认为 GPU prefill 数 |
| 测量有效性 | 客户端 CPU/RSS、调度延迟、掉发/积压、队列是否持续增长 | 发压端瓶颈或尚未稳态被隐去 |

Little's law 的 `L≈λW` 只适合匹配统计边界的稳定系统平均量，可作一致性核对，不能保证任何瞬间达到指定并发，也不能把动态 ramp 逐点强套等式。

### 7.3 不同窗口的 P99 不能取平均

整体分位数应从合并原始样本或可合并分布重新计算。例：一个窗口 1 次请求耗时 1000ms，另一个窗口 999 次请求均为 10ms，窗口 P99 的平均值为 505ms，而整体 P99 为 10ms（常见最近秩定义）。同样，分窗 throughput 的无权平均只有等时长时才与总量/总时长相符。

### 7.4 真实业务场景还需要 workload

缓慢升压能缓解启动时全部请求处于等待首 token 的同步现象，不能自动修复目标负载超过容量。真实场景还取决于 ISL/OSL 分布、长短 prompt 混合、prefix cache、Session 多轮与 think time、取消、重试及外部到达分布。持续排队如果是真实业务超载，应保留并报告；若只是人为 burst，才通过业务匹配的曲线消除。

## 8. 最小落地顺序建议

1. 一个 Trial 内支持一种明确控制量的 ramp -> hold，在阶段切换时保持现有请求不中断。
2. 全部正式事实可靠保留，增加阶段边界与稳态派生视图；明确 hold duration 与 total duration。
3. 显示“目标曲线 vs 实际曲线”，并提供调度晚到与客户端积压信息。
4. 再考虑 staircase、ramp-down、稳定窗口识别。prefill gate 是额外实验模式，需要明确 workload 语义；不应成为解决 TTFT 的默认遮蔽手段。

曲线插值、时间控制、队列、分母及分位数必须确定性实现。智能判断若加入，只适合准备前解释业务意图或运行后基于已有证据解释异常；不能进入发压时钟、动态改变原定测量窗口或改写请求事实。
