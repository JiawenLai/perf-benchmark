# 指标与报告

报告从事实表和 `metric_points` 查询构建。所有表格必须保留完整指标；显示层可以分组或折叠，但不能删除内容。

## 请求计数口径

- `offered` 是进入 Logical Request 生命周期的需求数，`total` 是它的兼容别名；
  `succeeded`、`failed`、`rejected`、`expired` 是互斥的逻辑终态；`admitted`
  是至少启动过一个 Attempt 的 Logical Request 数；
- retry 复用同一 `request_id`，因此不会放大 headline total、request throughput 或 goodput；
- `attempts` 是 drain 后已有终态的实际执行数，用于计算 attempt send rate；
  `retries` 是重试次数。CSV/XLSX 明细每行是一条 terminal attempt，并同时保留
  `request_id` 和 `attempt_id`；
- `actual_request_rate` 是兼容字段，等于 `admitted_logical_request_rate`；服务实际收到的
  执行速率看 `attempt_send_rate`；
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

formula v5 的 decode 汇总同时提供逐请求算术平均、`1 / mean(TPOT)` 调和口径、
按 `completion_tokens - 1` 加权的 token 加权平均，以及两端各去除 10% 样本后的截尾均值。

token cache 同时报告 usage 可观测请求数、可观测覆盖率、请求命中率和 token 命中率。
`cached_tokens` 缺失表示不可观测，不得作为未命中进入分母；token 命中率只在 usage 可观测且
`prompt_tokens > 0` 的请求上按 `sum(cached_tokens) / sum(prompt_tokens)` 计算。

formula v2 不再用普通 SSE event/chunk 或 ITL 数量猜测投机解码接受率。当前事实 schema 没有
accepted/rejected/draft counter 时显示 `-`；未来只有显式持久化服务端 counter 后才能生成 exact 指标。
# Steady、并发与缓存口径

`overall` 使用完整 Trial 测量时长。固定并发和固定活跃 Session 另按 `occupancy_v1`
寻找实际 occupancy 不低于 `ceil(target * 0.9)` 的最长连续区间；区间短于配置最小时长时
`steady_state_available=false`，该 Trial 保留总体统计，但不能作为有效 capacity/sweep 点。
运行尾部数据不足不会 drain 或删除事实，只计入 overall 和 underfill。

成功请求实际并发使用 Little's Law 的时间积分形式
`sum(success latency_i) / T`；全部 Attempt 并发使用所有 attempt 的 in-flight 时间积分。
两者分别提供 overall 和 steady 值，配置目标并发则单独保留，不能用目标值冒充实测值。

decode throughput 同时报告逐请求算术平均、`1 / mean(TPOT)`、按 decode token 加权平均，
以及去掉两端各 10% 样本后的 trimmed mean。缓存统计区分三种状态：正数为命中、显式 0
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
valid/expected/missing sample counts。console、HTML 和远端 outbox 先展示点级证据，再保留 Trial 明细。
