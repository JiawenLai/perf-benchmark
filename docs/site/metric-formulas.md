# 指标计算公式

用工作台的指标名称或结果中的指标代码搜索对应的公式。表中的单位来自正式结果。带「分布」的指标先产生一组样本，再计算均值、分位数等[统计值](statistic-formulas.md)。带「数值」的指标直接按该行公式汇总。统计时段和样本进入规则见[指标与测量](metrics.md)。

## 请求延迟

记 `S` 为请求发送，`F` 为首个可观察输出，`L` 为最后一个可观察输出，`E` 为响应协议完成。`O` 和 `I` 分别是服务端返回的输出与输入 Token 用量。以下请求分布通常选取发送时刻在窗口内的成功请求，并使用最后一次执行的请求数据。输出事件按客户端收到的顺序排列。

| 指标名称与代码 | 单位 | 计算公式 | 说明 |
| --- | --- | --- | --- |
| 首个输出耗时（TTFT） `ttft` | `s` | 分布 · 每请求 `F − S` | 首个可观察输出到达前的等待。需要流式响应和首输出时钟。 |
| 每 token 输出耗时（TPOT） `tpot` | `ms` | 分布 · 每请求 `(L − F) / (O − 1)` | 首个输出之后的平均每 Token 耗时。需要流式文本、至少两个输出事件、`L > F` 和服务端 `O > 1`。 |
| 输出间隔（ITL） `itl` | `ms` | 分布 · 每个相邻事件间隔 `t[i] − t[i−1]` | 汇总所选流式请求的相邻输出事件间隔。一个请求可贡献多个间隔。同次接收的间隔可以是 0。 |
| 请求总耗时（E2E） `e2e` | `s` | 分布 · 每请求 `E − S` | 从客户端发出到协议完成。流式响应可在最后一个有效输出后继续接收用量与结束帧。 |
| 收到末个输出的耗时 `time_to_last_output` | `ms` | 分布 · 流式 `L − S`，非流式 `E − S` | 最后输出边界。流式响应缺少末输出时钟时不可用。 |
| 响应收尾耗时 `response_drain` | `ms` | 分布 · `E − L` | 流式响应的末输出到协议完成的时间。两个时钟相同可记录为 0。 |
| 请求全流程耗时 `turn_total_duration` | `ms` | 分布 · `Turn 终态时间 − Turn 总计时起点` | 从首次进入 Turn 执行到 Turn 终态的全流程耗时，可包含重试经历。 |
| 从调度请求到接收完整响应的耗时 `effective_latency` | `s` | 分布 · `E − offered_ns` | 从调度发出请求到响应完成，包含发出到发送之间的等待。需要记录调度时钟。 |
| 输入阶段吞吐 `prefill_throughput` | `tok/s` | 分布 · 每请求 `I / (F − S 的秒数)` | 需要流式文本、输入 usage 和正的 TTFT。该速率包含客户端可观察的首输出等待。 |
| 输出阶段吞吐 `decode_throughput` | `tok/s` | 分布 · 每请求 `(O − 1) / (L − F 的秒数)` | 采用与标准 TPOT 相同的 Token 和输出跨度。 |
| 每次输出的 token 数（估算） `output_tokens_per_event_estimate` | `tok/event` | 分布 · `(O − 1) / (输出事件数 − 1)` | 流式文本的估算值。条件为 `O ≥ 输出事件数 > 1`。 |
| 推测解码接受率（代理估算） `speculative_acceptance_proxy` | `ratio` | 分布 · `1 − 1 / output_tokens_per_event_estimate` | 客户端依据事件和用量构造的代理估算。真实接受率需要服务端的接受与提议 Token 计数。 |

服务端逐请求诊断 `server_queue_time` 和 `server_ttft` 直接读取 vLLM 的 `queue_time_ms` 和 `time_to_first_token_ms`，各除以 1,000 后以秒保存。可在相关请求的事实中查看。 [逐请求实现](../../perf_benchmark/plugins/metrics/standard/formulas.py)

## 请求结果与吞吐

记 `D` 为计量窗口时长（秒）。请求统计按调度发出时钟 `offered_ns`、准入时钟 `admitted_ns`、发送时钟 `request_ns` 或响应完成时钟 `response_completed_ns` 选样。最终请求为 Turn，单次执行为 Attempt。

| 指标名称与代码 | 单位 | 计算公式 | 说明 |
| --- | --- | --- | --- |
| 调度请求数 `offered` | `requests` | 数值 · 窗口内发出的 Turn 数 | 按 `offered_ns` 归入窗口。 |
| 已进入执行的请求数 `admitted` | `requests` | 数值 · 窗口内发送的 Turn 数 | 正式汇总的请求分母，按发送时刻 `request_ns` 选样。 |
| 成功请求数 `succeeded` | `requests` | 数值 · `admitted` 中终态为成功的 Turn 数 | 统计最终结果。响应可在窗口结束后完成。 |
| 失败请求数 `failed` | `requests` | 数值 · `admitted` 中终态为失败的 Turn 数 | 一个有重试的 Turn 在此最多计一次。 |
| 取消请求数 `cancelled` | `requests` | 数值 · `admitted` 中终态为取消的 Turn 数 | 使用已记录的取消终态。 |
| 请求成功率 `success_rate` | `ratio` | 数值 · `succeeded / admitted` | `admitted = 0` 时为 0。 |
| 请求取消率 `cancellation_rate` | `ratio` | 数值 · `cancelled / admitted` | `admitted = 0` 时为 0。 |
| 执行次数（含重试） `attempts` | `attempts` | 数值 · 对 `admitted` 请求的执行次数求和 | 按 Turn 的发送窗口取样，包含这些请求的重试。 |
| 重试次数 `retries` | `attempts` | 数值 · `max(attempts − admitted, 0)` | 与 `attempts` 使用同一请求范围。 |
| 失败的执行次数 `failed_attempts` | `attempts` | 数值 · 窗口内开始且失败的 Attempt 数 | 按各次 Attempt 自己的开始时间选样。 |
| 取消的执行次数 `cancelled_attempts` | `attempts` | 数值 · 窗口内开始且取消的 Attempt 数 | 按各次 Attempt 自己的开始时间选样。 |
| 策略取消的请求数 `policy_cancelled` | `attempts` | 数值 · 窗口内开始、由场景策略取消的 Attempt 数 | 要求终态 cancelled，来源为 scenario。 |
| 策略取消率 `policy_cancellation_rate` | `ratio` | 数值 · `policy_cancelled / 窗口内开始的全部 Attempt 数` | 该分母为 0 时结果为 0。 |
| 请求 offer 速率 `offered_rps` | `req/s` | 数值 · `offered / D` | 调度发出速率。 |
| 请求准入速率 `admitted_rps` | `req/s` | 数值 · `窗口内准入的 Turn 数 / D` | 按 `admitted_ns` 选样。 |
| 已观测响应完成速率 `completed_rps` | `req/s` | 数值 · `窗口内有响应完成时钟的 Turn 数 / D` | 按响应完成时刻选样，不按成功状态过滤。 |
| 请求处理速率 `workload_rps` | `req/s` | 数值 · `窗口内成功完成的 Turn 数 / D` | 正式实测请求吞吐。允许请求在窗口前发送。 |

[计数、终态与流量汇总代码](../../perf_benchmark/plugins/metrics/standard/window_calculations.py)

## Token 用量与缓存

`input_tokens`、`output_tokens` 和两个平均用量使用窗口内发送的成功请求。总量、整窗 Token 吞吐和请求用量中的缓存统计使用窗口内完成的成功请求。总量可以汇总已报告的用量。整窗 Token 吞吐要求相应方向的每个成功完成请求都返回用量。使用本节的缓存命中指标时，除可观测数与可观测比例外，成功完成请求需全量报告缓存用量。

| 指标名称与代码 | 单位 | 计算公式 | 说明 |
| --- | --- | --- | --- |
| 输入 token 数 `input_tokens` | `tokens` | 分布 · 每请求的 `prompt_tokens` | 来自服务端 usage，样本缺失时保留原因。 |
| 输出 token 数 `output_tokens` | `tokens` | 分布 · 每请求的 `completion_tokens` | 来自服务端 usage。 |
| 平均输入 token 数 `mean_input_tokens` | `tokens/request` | 数值 · `窗口内发送的成功请求输入 Token 和 / 这些请求数` | 需要非空的成功集合和完整输入用量。 |
| 平均输出 token 数 `mean_output_tokens` | `tokens/request` | 数值 · `窗口内发送的成功请求输出 Token 和 / 这些请求数` | 需要非空的成功集合和完整输出用量。 |
| 输入 token 总数 `total_prompt_tokens` | `tokens` | 数值 · `Σ prompt_tokens` | 汇总窗口内成功完成请求中已报告的输入用量。零个成功完成请求时为 0。 |
| 输出 token 总数 `total_completion_tokens` | `tokens` | 数值 · `Σ completion_tokens` | 汇总窗口内成功完成请求中已报告的输出用量。零个成功完成请求时为 0。 |
| 整体输入吞吐 `workload_prompt` | `tok/s` | 数值 · `total_prompt_tokens / D` | 整体输入吞吐，要求完整输入用量。 |
| 整体输出吞吐 `workload_completion` | `tok/s` | 数值 · `total_completion_tokens / D` | 整体输出吞吐，要求完整输出用量。 |
| 整体 token 吞吐 `workload_total` | `tok/s` | 数值 · `(total_prompt_tokens + total_completion_tokens) / D` | 两种用量都需要覆盖全部成功完成请求。 |
| 每 GPU 输出 Token 吞吐 `workload_completion_per_gpu` | `tok/s` | 数值 · `workload_completion / gpu_count` | 要求完整输出用量和配置项 `pipeline.metrics.settings.gpu_count`。 |
| 可判断 token 缓存的请求数 `token_cache_observable_requests` | `requests` | 数值 · `具有 cached_tokens 的成功完成请求数` | 已报告的 0 也算可观测。 |
| token 缓存可观测比例 `token_cache_observation_rate` | `ratio` | 数值 · `可观测请求数 / 成功完成请求数` | 成功完成请求为空时为 0。 |
| 命中 token 缓存的请求数 `token_cache_hit_requests` | `requests` | 数值 · `cached_tokens > 0 的请求数` | 要求缓存用量完整。 |
| 请求的 token 缓存命中率 `token_cache_request_hit_rate` | `ratio` | 数值 · `命中请求数 / 可观测请求数` | 完整覆盖的空集合为 0。 |
| 缓存命中的 token 总数 `total_cached_tokens` | `tokens` | 数值 · `Σ cached_tokens` | 窗口内成功完成请求的缓存用量。 |
| 未命中缓存的输入 token 总数 `total_new_prompt_tokens` | `tokens` | 数值 · `max(Σ prompt_tokens − Σ cached_tokens, 0)` | 窗口内成功完成请求中未命中缓存的输入量。 |
| 输入 token 缓存命中率 `token_cache_token_hit_rate` | `ratio` | 数值 · `Σ cached_tokens / Σ prompt_tokens` | 要求缓存用量完整。输入 Token 和为 0 时为 0。 |
| 缓存输入 token 吞吐 `workload_cached_prompt` | `tok/s` | 数值 · `total_cached_tokens / D` | 每秒处理的缓存输入 Token。 |
| 非缓存输入 token 吞吐 `workload_new_prompt` | `tok/s` | 数值 · `total_new_prompt_tokens / D` | 每秒处理的未缓存输入 Token。 |
| vLLM 前缀缓存查询 token 数 `prefix_cache_query_tokens` | `tokens` | 数值 · `Σ(结束计数 − 基线计数)` | 仅在 `overall` 发布。使用 vLLM 的前缀缓存查询 Token 计数器。 |
| vLLM 前缀缓存命中 token 数 `prefix_cache_hit_tokens` | `tokens` | 数值 · `Σ(结束计数 − 基线计数)` | 仅在 `overall` 发布。使用对应的命中 Token 计数器。 |
| vLLM 前缀缓存命中率 `prefix_cache_hit_rate` | `ratio` | 数值 · `prefix_cache_hit_tokens / prefix_cache_query_tokens` | 查询增量为 0、采集不全或计数器重置时，相应值不可用。 |

服务端前缀缓存计数与每个请求的 `cached_tokens` 用量分别记录。前者从同一正式测量窗口的指标采样求增量并排除预热。 [Token 汇总代码](../../perf_benchmark/plugins/metrics/standard/distribution_calculations.py) · [前缀缓存采样校验](../../perf_benchmark/integrations/prefix_cache_observation.py)

## 阶段吞吐

只考虑成功、流式、文本请求。输入阶段为 `[S, F)`，用逐请求 `prefill_throughput` 作为阶段速率。输出阶段为 `[F, L)`，用 `decode_throughput` 作为阶段速率。将各区间裁到统计窗口内，重叠时相加速率。积分为 `Σ(区间速率 × 与窗口重叠秒数)`。活跃时长取各有效区间的并集。

| 指标名称与代码 | 单位 | 计算公式 | 说明 |
| --- | --- | --- | --- |
| 全窗口预填充吞吐（Effective） `effective_prefill_throughput` | `tok/s` | 数值 · `输入阶段积分 / D` | 分母保留窗口内的空闲时间。 |
| 预填充活跃时段吞吐（Active） `active_prefill_throughput` | `tok/s` | 数值 · `输入阶段积分 / 输入活跃秒数` | 分母取至少一个输入阶段在运行的时段。 |
| 全窗口解码吞吐（Effective） `effective_decode_throughput` | `tok/s` | 数值 · `输出阶段积分 / D` | 整窗平均。 |
| 解码活跃时段吞吐（Active） `active_decode_throughput` | `tok/s` | 数值 · `输出阶段积分 / 输出活跃秒数` | 分母取至少一个输出阶段在运行的时段。 |
| 全窗口总 Token 吞吐（Effective） `effective_total_throughput` | `tok/s` | 数值 · `(输入积分 + 输出积分) / D` | 两个阶段共享一个总时长。 |
| 活跃时段总 Token 吞吐（Active） `active_total_throughput` | `tok/s` | 数值 · `(输入积分 + 输出积分) / 两阶段的活跃并集秒数` | 输入和输出同时活跃的一段时间只计一次。 |

存在可观察阶段但缺少相应 Token 用量时，受影响的阶段和总值不可用。总值允许仅有一个阶段具备可用数据。 [阶段积分实现](../../perf_benchmark/plugins/metrics/standard/phase_rates.py)

## 并发、负载与队列

对调度记录的占用轨迹 `Q(t)`，时间加权值为 `Σ(占用值 × 子区间时长) / D`。每个子区间裁到统计窗口内，并沿用窗口起点时的占用状态。下列目标值来自 Trial 的负载配置。

| 指标名称与代码 | 单位 | 计算公式 | 说明 |
| --- | --- | --- | --- |
| 目标并发请求数 `target_concurrency` | `requests` | 数值 · `load_profile.target_concurrency` | 调度目标。无并发目标时不可用。 |
| 成功请求的平均并发数 `successful_concurrency` | `requests` | 数值 · `Σ(成功请求的 [S, E) 与窗口的重叠时长) / D` | 仅包含最终成功的请求。 |
| 同时执行的请求数 `actual_in_flight_concurrency` | `requests` | 数值 · `in_flight 占用的时间加权平均` | 使用客户端运行时记录的在途占用。 |
| 同时进行的会话数 `actual_active_sessions` | `sessions` | 数值 · `active_sessions 占用的时间加权平均` | 使用正在执行的会话占用。 |
| 已预留的会话数 `reserved_sessions` | `sessions` | 数值 · `reserved_sessions 占用的时间加权平均` | 使用调度器记录的会话预留占用。 |
| 首输出前在途 `pre_output_concurrency` | `requests` | 数值 · `Σ([S, first_or_end) 与窗口的重叠时长) / D` | 客户端首输出前在途。对于有完成时钟且无首输出的请求，边界取响应结束。 |
| 首输出后在途 `output_concurrency` | `requests` | 数值 · `Σ([F, E) 与窗口的重叠时长) / D` | 客户端首输出后在途，包含响应收尾。两项阶段并发要求重叠请求具备完整的流式文本阶段计时。 |
| 目标并发会话数 `target_active_sessions` | `sessions` | 数值 · `load_profile.max_active_sessions` | 调度配置中的活跃会话上限。 |
| 目标请求到达速率 `target_request_rate` | `req/s` | 数值 · `load_profile.target_request_rate` | 配置的请求到达速率。 |
| 目标会话到达速率 `target_session_rate` | `sessions/s` | 数值 · `load_profile.target_session_rate` | 配置的会话到达速率。 |
| 实际请求到达速率 `actual_request_rate` | `req/s` | 数值 · `(N − 1) / (最晚准入 − 最早准入的秒数)` | 按窗口内实际准入的 Attempt 计算，含可观测重试。需要至少两条准入记录和正的跨度。 |
| 实际会话到达速率 `actual_session_rate` | `sessions/s` | 数值 · `(N − 1) / (最晚发出 − 最早发出的秒数)` | 按窗口内发出的会话计算。需要至少两条记录和正的跨度。 |
| 调度延迟 `scheduler_lag` | `ms` | 数值 · `mean(实际发出时刻 − 计划发出时刻)` | 按准入时刻选取 Attempt，有效时钟才参与均值。 |
| 最大调度延迟 `scheduler_lag_max` | `ms` | 数值 · `max(实际发出时刻 − 计划发出时刻)` | 与调度延迟均值使用相同范围。 |
| 请求排队时间 `request_queue_delay` | `ms` | 数值 · `mean(Attempt 准入时刻 − 发出时刻)` | 按准入时刻选取 Attempt。 |
| 会话排队时间 `session_queue_delay` | `ms` | 数值 · `mean(会话准入时刻 − 发出时刻)` | 按准入时刻选取会话。 |
| 等待执行的请求数 `request_pending_depth` | `requests` | 数值 · `request_pending 的时间加权平均` | 客户端记录的请求等待队列深度。 |
| 等待执行的会话数 `session_pending_depth` | `sessions` | 数值 · `session_pending 的时间加权平均` | 调度器记录的会话等待队列深度。 |
| 统计时段长度 `window_duration` | `s` | 数值 · `(窗口结束 ns − 开始 ns) / 1,000,000,000` | 这一窗口的正式时长。 |
| 测试收尾等待时间 `drain_duration` | `ms` | 数值 · `(运行收尾完成时刻 − 负载发出结束时刻) / 1,000,000` | 使用 Trial 的调度收尾事实，各可用窗口读取同一时长。标准调度未记录生产结束时刻时为 0。 |
| 负载受需求量限制 `demand_limited` | `boolean` | 数值 · `请求或会话到达时钟出现 late_arrivals 时为 1，否则为 0` | 来自调度器对负载供给状态的记录。 |

[负载和窗口计算](../../perf_benchmark/plugins/metrics/standard/window_calculations.py) · [占用积分实现](../../perf_benchmark/plugins/metrics/standard/occupancy.py)

## 会话结果

记 `M` 为开始时刻在窗口内的会话集合。会话的计划请求轮数与成功轮数来自运行时 Session 事实。

| 指标名称与代码 | 单位 | 计算公式 | 说明 |
| --- | --- | --- | --- |
| 会话总耗时 `session_duration` | `ms` | 分布 · 每个会话 `结束 − 开始` | 对 `M` 统计，包括已记录的不同终态。 |
| 每个会话的请求数 `session_turns` | `turns` | 分布 · 每个会话的 `turn_count` | 对 `M` 统计计划请求轮数。 |
| 会话首轮请求的首个输出耗时 `session_first_turn_ttft` | `s` | 分布 · `每个会话最早的已记录请求的 TTFT` | 从窗口内发送且成功的首轮请求取有效值。 |
| 会话后续请求的首个输出耗时 `session_subsequent_turn_ttft` | `s` | 分布 · `每个会话非首轮请求的 TTFT` | 从窗口内发送且成功的后续请求取有效值。 |
| 已启动的会话数 `sessions_started` | `sessions` | 数值 · `M 的大小` | 按会话开始时刻选样。 |
| 已完成的会话数 `sessions_completed` | `sessions` | 数值 · `窗口内结束且成功的会话数` | 按会话结束时刻选样。 |
| 失败的会话数 `sessions_failed` | `sessions` | 数值 · `窗口内结束且失败的会话数` | 按会话结束时刻选样。 |
| 会话已完成请求总数 `session_completed_turns_total` | `turns` | 数值 · 对 `M` 求 `Σ succeeded_turns` | 统计会话内成功完成的请求轮次。 |
| 会话预期请求总数 `session_expected_turns_total` | `turns` | 数值 · 对 `M` 求 `Σ turn_count` | 统计会话计划的请求轮数。 |
| 未完成的会话数 `session_incomplete_count` | `sessions` | 数值 · `M 中 succeeded_turns < turn_count 的会话数` | 比较每个会话内的成功数和计划数。 |
| 会话成功率 `session_success_rate` | `ratio` | 数值 · `M 中成功的会话数 / M 的大小` | `M` 为空时为 0。 |

## 达标吞吐与 SLO

### 标准 Goodput 规则

配置 `pipeline.metrics.settings.goodput.rules` 时，对窗口内发送且最终成功的请求检查全部规则。每条规则按配置比较 TTFT、TPOT 或 E2E，支持上限和下限。规则读取正式指标的单位。任一规则不满足或缺少所需指标的请求不进入达标数。

| 指标名称与代码 | 单位 | 计算公式 | 说明 |
| --- | --- | --- | --- |
| 符合性能要求的请求数 `goodput_qualified` | `requests` | 数值 · `满足全部已配置规则的成功请求数` | 使用同一请求起始时段。 |
| 符合性能要求的请求速率 `goodput_rate` | `req/s` | 数值 · `goodput_qualified / D` | 每秒达标请求。 |
| 符合性能要求的请求比例 `goodput_percentage` | `ratio` | 数值 · `goodput_qualified / admitted` | 分母包含该范围内失败与取消的请求。分母为 0 时为 0。 |

### Serving Goodput

`--goodput` 或 `goodput_slos` 产生下列单独的指标，公式版本为 `serving-goodput-v2`。SLO 使用毫秒上限，选取窗口内发送的请求。失败请求进入可判定数并计作未达标。取消请求从分母排除。成功请求须有相应观测值才进入该项分母。联合分母要求具备所有配置项所需观测。检查 `e2el` 时取正式 E2E 的毫秒值。若已知 `O > 1` 且 E2E 与 TTFT 可用，SLO 检查的 TPOT 取 `(E2E − TTFT) / (O − 1)`，使用毫秒。已知 `O ≤ 1` 时在该检查中使用 0。

| 指标名称与代码 | 单位 | 计算公式 | 说明 |
| --- | --- | --- | --- |
| 达标请求速率 `request_goodput` | `req/s` | 数值 · `全部达标的可判定请求数 / D` | 要求有可判定请求和正的窗口时长。 |
| 达标输出 token 速率 `output_token_goodput` | `tok/s` | 数值 · `全部达标请求的 Σ completion_tokens / D` | 要求有可判定请求、正的窗口时长，以及达标请求的完整输出用量。 |
| 全部 SLO 达标比例 `slo_attainment` | `ratio` | 数值 · `slo_conforming / slo_determined` | 联合达标比例。联合分母为 0 时不可用。 |
| 全部 SLO 达标请求数 `slo_conforming` | `requests` | 数值 · `全部配置项达标的请求数` | 每个请求最多计一次。 |
| 全部 SLO 可判定请求数 `slo_determined` | `requests` | 数值 · `失败请求数 + 所有配置项都可判定的成功请求数` | 使用联合规则的可判定条件。 |
| TTFT SLO 达标比例 `slo_attainment_ttft` | `ratio` | 数值 · `slo_conforming_ttft / slo_determined_ttft` | 配置 TTFT 后产生。分母为 0 时不可用。 |
| TTFT SLO 达标请求数 `slo_conforming_ttft` | `requests` | 数值 · `TTFT 不超过上限的成功请求数` | 只检查 TTFT。 |
| TTFT SLO 可判定请求数 `slo_determined_ttft` | `requests` | 数值 · `失败请求数 + 有 TTFT 的成功请求数` | TTFT 单项分母。 |
| TTFT SLO 上限 `goodput_slo_ttft_ms` | `ms` | 数值 · `配置的 TTFT 上限` | 用于核对本次规则。 |
| TPOT SLO 达标比例 `slo_attainment_tpot` | `ratio` | 数值 · `slo_conforming_tpot / slo_determined_tpot` | 配置 TPOT 后产生。分母为 0 时不可用。 |
| TPOT SLO 达标请求数 `slo_conforming_tpot` | `requests` | 数值 · `SLO 检查 TPOT 不超过上限的成功请求数` | 采用本节的 TPOT 检查口径。 |
| TPOT SLO 可判定请求数 `slo_determined_tpot` | `requests` | 数值 · `失败请求数 + 可检查 TPOT 的成功请求数` | TPOT 单项分母。 |
| TPOT SLO 上限 `goodput_slo_tpot_ms` | `ms` | 数值 · `配置的 TPOT 上限` | 用于核对本次规则。 |
| E2EL SLO 达标比例 `slo_attainment_e2el` | `ratio` | 数值 · `slo_conforming_e2el / slo_determined_e2el` | 配置 E2EL 后产生。分母为 0 时不可用。 |
| E2EL SLO 达标请求数 `slo_conforming_e2el` | `requests` | 数值 · `E2E 不超过上限的成功请求数` | 只检查响应总耗时。 |
| E2EL SLO 可判定请求数 `slo_determined_e2el` | `requests` | 数值 · `失败请求数 + 有 E2E 的成功请求数` | E2EL 单项分母。 |
| E2EL SLO 上限 `goodput_slo_e2el_ms` | `ms` | 数值 · `配置的 E2EL 上限` | 用于核对本次规则。 |

[独立 SLO 计算实现](../../perf_benchmark/plugins/metrics/standard/goodput.py) · [可选 AISBench 与 AgentX 口径](metric-profiles.md)
