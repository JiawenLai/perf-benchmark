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

支持 mean、P50、P90、P95、P99、截尾均值和调和平均。调和平均列使用明确名称：`Harmonic mean (1 / mean TPOT)`。

投机解码指标只在协议 adapter 提供 accepted、rejected、draft 等原始字段时计算。服务没有提供时
显示 `-`，不会用普通 decode 数据猜测投机结果。
