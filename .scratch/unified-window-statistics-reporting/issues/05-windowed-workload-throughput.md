# 05 — Windowed Workload Throughput

**What to build:** 让用户在五个窗口中直接比较 Logical Request 吞吐和各类 token 吞吐，从而理解不同时间段的总负载。

**Blocked by:** 04 — Steady and Steady-Core Windows

**Status:** resolved

- [x] 每个可用窗口报告 request throughput、input token throughput、new input throughput、cached input throughput、output token throughput 和 total token throughput。
- [x] 吞吐分子只计入完整落入窗口的合格 Logical Requests，分母使用窗口墙钟时长。
- [x] cached/new input throughput 使用持久化 usage 事实，不可观测 cache usage 不被猜测为 miss。
- [x] output token throughput、Decode throughput 和 total token throughput 保持为不同指标，单位和名称清晰。
- [x] 无合格 Logical Request 的窗口显示 unavailable，不伪造零吞吐。
- [x] 吞吐指标自动出现在统一矩阵和统计导出中。

## Answer

Formula v6 现以五个持久化 Trial window 的精确纳秒边界和墙钟时长计算
Logical Request 与 token 负载吞吐。分子只读取成功 Logical Request 指向的
terminal Attempt，并要求 Attempt 的 started/completed 都落在当前窗口内；因此 retry、
孤立 Attempt、measured 起点之前和结束之后的请求都不会放大吞吐。

六个 workload metric 在每个可用窗口均进入统一矩阵和 formula v6 metric
points，request 使用 `req/s`，token 使用 `tokens/s`。显式 cache 0 按 miss 事实
计算；任一合格请求的 cache usage 不可观测时，cached/new input throughput 持久化为
NULL/unavailable，不从 prompt token 猜测未命中。无合格请求的窗口同样保留六行
unavailable 指标，CSV 统计导出直接读取这些 metric points；Trial output、
Decode throughput 和 total token throughput 保持独立名称和数值。

聚焦回归覆盖五窗口精确分子/分母、非零 measured offset、terminal Logical Request
去重、cache usage 缺失、稀疏窗口 unavailable、metric point 单位和 CSV 可见性。
投影/存储/Console/导出聚焦集 `101 passed`；完整非 E2E 回归 `1038 passed`，
客户端开销门槛有一次本机噪声超限并在单项重跑时 `2 passed`。Ruff、`compileall`、
`uv lock --check` 和 `git diff --check` 均通过。
