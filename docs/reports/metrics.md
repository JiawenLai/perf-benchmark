# 指标与报告

报告从事实表和 `metric_points` 查询构建。所有表格必须保留完整指标；显示层可以分组或折叠，但不能删除内容。

## 请求计数口径

- `offered` 是进入 Logical Request 生命周期的需求数；
  `succeeded`、`failed`、`rejected`、`expired` 是互斥的逻辑终态；`admitted`
  是至少启动过一个 Attempt 的 Logical Request 数；
- retry 复用同一 `request_id`，因此不会放大 headline total、request throughput 或 goodput；
- `attempts` 是 drain 后已有终态的实际执行数，`retries` 是重试次数；
  `requests-csv` 和 XLSX request details 从每条 Logical Request 出发左连接全部 Attempt，
  因此同时保留 `request_id`、`terminal_attempt_id` 和 `attempt_id`，也不会丢失没有 Attempt
  的 rejected/expired 请求；
- rejected/expired 没有 HTTP attempt，不计为 HTTP failed；
- `unmet_permits` 是开放环到达许可没有兑现，不等于 rejected 或 expired。它直接来自
  append-only `arrival_facts`，不会从请求失败数反推。

上述 offered、admitted、rejected、expired、attempts、retries 和 unmet permits 均写入
versioned `metric_points`。控制台、HTML/CSV/XLSX 导出和 MySQL Run/Trial projection 从这些
事实与 metric points 读取相同值；rejected、expired 和 unmet permits 不进入 HTTP failed。

## 延迟

- TTFT：首 token 时间；
- TPOT：每输出 token 时间；
- E2E：完整请求耗时；
- ITL：token 间延迟列表。

这些值从 Attempt 事实计算。P90/P95/P99、截尾均值和调和平均由结果查询/投影层统一实现，
容量判断和不同报告格式不能各自维护另一套分位数公式。

## 吞吐

| 指标 | 含义 |
|---|---|
| Prefill throughput | 每个请求的输入 token 处理吞吐 |
| Decode throughput | 每个请求的输出 token 解码吞吐 |
| Input throughput | Trial 内全部输入 token 吞吐 |
| New input throughput | Trial 内非缓存输入 token 吞吐 |
| Cached input throughput | Trial 内缓存命中输入 token 吞吐 |
| Output throughput | Trial 内输出 token 吞吐 |
| Total workload throughput | Trial 内输入和输出 token 合计吞吐 |

`output throughput` 不等于 decode latency，也不等于 total workload throughput。报告同时保留逐请求
分布和 Trial 聚合口径。

## 聚合

formula v6 对每个有效时间窗口统一保存 `n`、`eligible_n`、AM、样本标准差、双侧
10% Trimmed AM、P1/P5/P10/P50/P90/P95/P99、Min 和 Max。百分位数直接使用
NumPy `percentile(..., method="inverted_cdf")`，因此结果总是一个真实观测值，不做线性插值；
样本标准差使用 `std(..., ddof=1)`，单样本时为 unavailable。

TPOT Token-WM 使用 `completion_tokens - 1` 作为权重：

```text
sum(request_tpot * decode_tokens) / sum(decode_tokens)
```

Decode throughput Token-WM 独立使用相同 token 权重对逐请求 decode throughput 加权；HM
使用逐请求吞吐的标准调和平均。二者都不是 Trial 全局 output throughput。

token cache 同时报告 usage 可观测请求数、可观测覆盖率、请求命中率和 token 命中率。
`cached_tokens` 缺失表示不可观测，不得作为未命中进入分母；token 命中率只在 usage 可观测且
`prompt_tokens > 0` 的请求上按 `sum(cached_tokens) / sum(prompt_tokens)` 计算。

formula v2 不再用普通 SSE event/chunk 或 ITL 数量猜测投机解码接受率。当前事实 schema 没有
accepted/rejected/draft counter 时显示 `-`；未来只有显式持久化服务端 counter 后才能生成 exact 指标。
# Steady、并发与缓存口径

统计窗口固定为 `overall`、`last30s`、`drop_first_20pct`、`steady`、`steady_core`。
`overall` 使用完整 Trial 测量时长；`last30s` 使用实际的最后最多 30 秒；
`drop_first_20pct` 去掉 measured 墙钟时间的前 20%。固定并发和固定活跃 Session 另按 `occupancy_v1`
寻找实际 occupancy 不低于 `ceil(target * 0.9)` 的最长连续区间；区间短于配置最小时长时
`steady_state_available=false`，该 Trial 保留总体统计，但不能作为有效 capacity/sweep 点。
`steady_core` 再按 steady 墙钟时长去掉开头和结尾各 10%。窗口不可用时保存明确原因，
不回退或复制 overall。按时间裁剪与按指标值排序的 Trimmed AM 是两个独立口径。
运行尾部数据不足不会 drain 或删除事实，只计入 overall 和 underfill。

成功请求实际并发使用 Little's Law 的时间积分形式
`sum(success latency_i) / T`；全部 Attempt 并发使用所有 attempt 的 in-flight 时间积分。
两者分别提供 overall 和 steady 值，配置目标并发则单独保留，不能用目标值冒充实测值。

decode throughput 同时报告逐请求 AM、HM、Token-WM 和 Trimmed AM。缓存统计区分三种状态：正数为命中、显式 0
为可观测 miss、缺失为 unavailable；命中请求率和 token 命中率分别使用可观测请求数及
可观测 prompt token 数作分母。Session 另外报告首轮/后续轮 TTFT、completed/expected
turns、incomplete Session 和逐轮缓存命中。

`client_health_v1` 将 event-loop lag、dispatch lag、cgroup CPU 利用率、RSS/cgroup memory、
结果队列、进程 FD、aiohttp connector 和 feed starvation 与显式阈值比较。connector diagnostics
保存 limit、acquired/idle/waiter、connector-owned socket 高水位、连接新建/复用/异常、连接获取
单次最大等待及累计等待；门禁使用单次最大等待，避免运行越久越容易误报。

feed starvation 只统计调度器当时有 request/session 槽位、没有可发送输入，并被返回有效 unit
的 feed fetch 阻塞的时间。正常后台预取、已有 ready turn、请求槽已满和 terminal exhaustion 不算
starvation。FD 由每个 measured Trial 的单一有界 observer 周期采样，只保留 baseline/final/peak；
peak utilization 驱动门禁，采样不进入逐请求 hot path，也不保留无界时序。客户端不健康不会改写
服务请求成功率，但会令 `capacity_qualified` 和 `sweep_qualified` 为 false。

Sweep Point 使用 `repetition-v2` 事实。每个 metric 独立执行 `min_valid_repetitions`：不足时
`value=NULL`、`availability=unavailable`、reason 为 `insufficient_metric_samples`；满足时保存
median、mean、MAD、CV、min/max、10% trimmed mean 和确定性 bootstrap median CI，并同时保存
valid/expected/missing sample counts。这些名称只属于跨 Trial 的 Point Summary，不是 Trial
Statistics alias。Comparison HTML、CSV 和 XLSX 将 Point Summary 与 Trial Statistics 分层展示。
