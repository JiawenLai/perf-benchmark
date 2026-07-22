# 吞吐口径

`output throughput` 只表示输出 token 吞吐，不等同于 decode latency，也不等同于 total workload throughput。

| 指标 | 含义 |
|---|---|
| Prefill throughput | 输入 token 处理吞吐 |
| Decode throughput | 输出 token 解码吞吐 |
| Input throughput | 全部输入 token 吞吐 |
| New input throughput | 非缓存输入 token 吞吐 |
| Cached input throughput | 缓存命中输入 token 吞吐 |
| Output throughput | 输出 token 吞吐 |
| Total workload throughput | 输入和输出 token 合计吞吐 |

报告会同时保留逐请求和 Trial 聚合口径。
