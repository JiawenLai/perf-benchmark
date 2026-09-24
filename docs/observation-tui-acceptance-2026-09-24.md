# 运行期 TUI 独立进程对照

2026-09-24 使用 `benchmarks/observation.py --tui` 在同一工作树进行五轮交错、独立进程成对对照。
两组均启用生产 Observer 和 SQLite；TUI 组另在隔离 PTY 中启动实际 Rich Live 子进程，
每秒读取 Observer 的 Unix socket 快照。负载是 Go HTTP 夹具、`full` 执行链、并发 32、
每响应 64 chunk、warmup 2 秒、测量 5 秒、rate 20。原始逐轮记录：
`/tmp/perf-tui-acceptance-final-20260924.json`。对照期间代码保持固定。

| 指标 | TUI 相对基础 Observer 的成对中位数 | 五轮 bootstrap 95% 区间 | 门槛 |
| --- | ---: | ---: | --- |
| 吞吐 | 0.00% | [0.00%, 0.00%] | 下降不超过 1% |
| TTFT P99 | +0.03% | [-0.56%, +0.08%] | 上升不超过 2% |
| E2E P99 | +0.00% | [-0.12%, +0.06%] | 上升不超过 2% |

基础组最高 loop lag P99 为 3.51 ms，TUI 组为 3.09 ms，均低于 10 ms。
十次运行均无 writer 错误、Observation degraded、门槛检查错误或已提交事实数缺口。
此结果只覆盖上述本地负载；高并发、真实模型服务和不同终端尺寸仍需同条件复测。
