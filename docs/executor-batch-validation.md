# Executor 批量交接验证

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

2026-09-15 · macOS arm64 · CPython 3.12.9 · Rust 1.87.0。

本文保留该轮历史结果；后续 raw 对照修复和大正文诊断见 [性能验收修复记录](executor-performance-fix-validation.md)。

## 实现

- 五协议共用同步 submit/cancel；Rust 持有 HTTP 任务，每个 Trial 只有一个 Python 完成消费者。
- `wait_ready()` 只等待通知；同步 `drain()` 最多取 128 条已就绪事件，不等待凑批。取消等待不会取走结果。
- 正文导出在批量交接持有 GIL 时释放，随后返回一次性转换的 `NativeResult`；正常请求不再用独立阻塞任务释放正文，也不再逐字段调用 Rust getter。
- 批内逐条让出 Python 循环，避免把完成批次变成下一轮集中提交；清除完成事件的局部引用，空闲消费者不持有最后一个结果。
- 关闭确认任务和队列均已结束。消费/转换失败先关闭 HTTP，再释放剩余导出并结算等待者；重复取消和关闭保持幂等。
- HTTP、SSE、五协议 Decoder、同源时钟、计时边界、连接策略、AttemptResult 和 SQLite schema 保持原有契约。

该验收记录对应的 Python 桥接路径为 `perf_benchmark/runtime/rust_executor.py`（后续已移除）；保留的源码参考为 [Rust 交接](../perf_benchmark/runtime/http/rusthttp/src/binding.rs)、[正文所有权](../perf_benchmark/runtime/http/rusthttp/src/body.rs)。

## 正确性与交付

- `uv lock --check` 通过；最终 `uv run --no-sync pytest`：1,045 passed / 14 skipped，无 warning。
- 当前主线独立覆盖检查：376 passed / 4 skipped；Executor 语句与分支综合覆盖率 **94.49%**，原 90% 门槛未修改。
- Rust workspace debug / release 各 26 项测试通过；fmt、Clippy `-D warnings` 和修改文件 Ruff 通过。
- `PYTHONMALLOC=debug`：37 项原生生命周期 / HTTP 用例通过。覆盖共享指针、只读来源校验、上传背压取消、提前响应、终态前释放、取消消费等待、转换失败、闲置结果回收及关闭竞态。
- wheel 隔离安装：193 项 Executor 测试通过；清空 PATH 并确认无 Cargo 后，22 项测试覆盖五协议；sdist 在仓库外重新构建成功。
- 核心物理行数 **9558**；8,500 预警 / 10,000 硬门槛不变。
- Linux、Windows、其他 CPython 版本、非 root 离线容器与真实模型尚未在本机验收。Docker daemon 不可用，工具链没有 Miri；Python debug allocator 不等同于 Rust 内存检查。

## 配对方法

冻结的 Worker 为之前实际源码快照，见 [Worker 验证及归档](executor-pyo3-validation.md)。本轮修改前的 PyO3 源码也单独冻结并从该源码重建扩展，没有以 HEAD 代替工作区。
前版 PyO3 归档：[源码](../benchmarks/reports/executor-pyo3-pre-batch-baseline.tar.gz)；SHA256 `ba957613e4ef56fac29afa8bc5621723959b4a25d35d839655bd7358a4f38a0d`。

同机、同 Mock、trial 连接池，预热 2 s / 测量 10 s；每类负载 Worker 与当前实现交替运行五组，短请求另加入重构前 PyO3，共 55 次运行。全部请求成功，正文 SHA256 在配对内相同。未开启侵入式 cProfile；生产负载与门槛未降低。

CPU 是测量窗口累计秒数：Worker 的 host + worker 总量，对比进程内实现的整个 Python/Rust 进程。RSS 是同步采样组合峰值；完整原始记录含采样起止偏差。下表均为五次中位数，数字顺序为 **Worker → 当前实现**。

| 负载 | 请求/s | CPU s | RSS MiB | TTFT P99 ms | E2E P99 ms | loop P99 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 短请求 C32 | 11143.20 → 11245.60 | 14.34 → 14.15 | 116.38 → 109.80 | — → — | 0.17 → 0.17 | 0.19 → 0.14 |
| 长流 C256 | 383.90 → 384.00 | 2.99 → 2.83 | 143.08 → 133.27 | 10.27 → 10.22 | 640.32 → 640.25 | 2.05 → 1.77 |
| 1 MiB 正文 C16 | 298.70 → 317.80 | 9.34 → 3.13 | 126.77 → 107.62 | 22.37 → 23.86 | 52.34 → 54.36 | 0.99 → 1.37 |
| 完整 Pipeline C32 | 387.10 → 389.90 | 4.06 → 4.00 | 227.06 → 217.16 | 10.61 → 10.51 | 80.93 → 80.55 | 3.21 → 3.16 |
| 两轮 continuation C32 | 382.60 → 387.60 | 2.87 → 2.64 | 116.41 → 108.05 | 11.75 → 11.00 | 81.86 → 81.27 | 2.42 → 2.17 |

短请求相对重构前 PyO3：

| 实现 | 请求/s | CPU s | E2E P99 ms | loop P99 ms |
| --- | ---: | ---: | ---: | ---: |
| 重构前 PyO3 | 11964.600 | 19.801 | 0.495 | 0.706 |
| 当前批量交接 | 11245.600 | 14.155 | 0.172 | 0.138 |

相对重构前 PyO3，短请求 CPU 用时下降约 29%、P99 降低约 65%，吞吐低约 6%；相对 Worker，短请求吞吐和尾延迟基本持平。不能据此宣称所有指标同时改善。

大正文 CPU 用时下降约 67%、吞吐提高约 6%，E2E P99 增加约 3.9%、TTFT P99 增加约 6.7%。实际 HTTP 并发中位数由 14.87 增至 15.79；两版在相同配置下的实际负载强度不同。这是可见差异，尚不能仅由该对照确定延迟增加的原因；不把这项结果写成延迟优化。

| 负载 | 输出事件间隔 P99 ms，Worker → 当前 | 服务端 Write+Flush 平均耗时 ms，Worker → 当前 |
| --- | ---: | ---: |
| 短请求 C32 | — → — | — → — |
| 长流 C256 | 10.067 → 10.058 | 0.00343 → 0.00350 |
| 1 MiB 正文 C16 | 11.926 → 12.538 | 0.01737 → 0.01610 |
| 完整 Pipeline C32 | 10.270 → 10.204 | 0.00761 → 0.00727 |
| 两轮 continuation C32 | 10.875 → 10.426 | 0.01291 → 0.01141 |

输出事件间隔不等于 token ITL；Write+Flush 是服务端应用调用耗时，不是内核阻塞时间。非流式 TTFT / 输出事件间隔保持 unavailable。

## 原 C1000 门槛

执行原测试入口，C1000 / 64 输出事件 / 20 事件每秒 / 预热 5 s / 测量 20 s / 每场景三次，未修改断言或参数。两次完整运行均保留：

| 运行 | 整条测试结果 | 场景 | loop P99 ms（三次） | 失败请求（三次） |
| --- | --- | --- | --- | --- |
| 1 | 未通过 | raw | 8.867 / 9.750 / 2.938 | 0 / 0 / 1000 |
| 1 | 未通过 | single | 1.904 / 2.007 / 2.048 | 0 / 0 / 0 |
| 1 | 未通过 | multi | 1.712 / 2.061 / 2.062 | 0 / 0 / 0 |
| 1 | 未通过 | full | 3.064 / 2.716 / 3.813 | 0 / 0 / 0 |
| 1 | 未通过 | hook | 1.941 / 2.052 / 1.091 | 0 / 0 / 0 |
| 2 | 未通过 | raw | 11.229 / 11.412 / 13.577 | 0 / 0 / 0 |
| 2 | 未通过 | single | 1.968 / 2.015 / 1.250 | 0 / 0 / 0 |
| 2 | 未通过 | multi | 2.062 / 2.047 / 1.058 | 0 / 0 / 0 |
| 2 | 未通过 | full | 2.876 / 2.992 / 3.453 | 0 / 0 / 0 |
| 2 | 未通过 | hook | 2.057 / 2.055 / 1.065 | 0 / 0 / 0 |

首次运行的 Rust single / multi / full / hook 均无请求失败或队列溢出；full 每次提交 8,000 条 Turn。整条测试因第三次 raw 参考客户端的 1,000 个失败请求而失败，raw 的负载达到率为 22.58%。raw 使用独立 aiohttp 路径，未修改此路径；该次失败的根因尚未确定。

复跑的 raw 请求全部成功，但三组 loop P99 均超过原 10 ms 门槛。两次运行的 24 组 Rust 主线均满足原有对应检查；六组 full 均提交 8,000 条 Turn，没有复现 Metrics 队列溢出。整条测试仍然失败，不删除首次失败，也不将复跑视为已修复 raw 的证据。大正文尾延迟增加与 raw 不稳定性仍需进一步验证，整体性能验收不能写成无条件通过。

## 证据

[原始记录、环境与源码 hash、覆盖率、验证日志、复现脚本](../benchmarks/reports/executor-batch-validation.json.gz)。构建产物位于本地 `/tmp/perf-batch-final-dist/`，未发布包、commit 或 push。

等待与消费分离遵循 [pyo3-async-runtimes 的取消语义](https://docs.rs/pyo3-async-runtimes/0.29.0/pyo3_async_runtimes/tokio/fn.future_into_py.html)：Python Future 取消可以取消包装的 Rust Future，实际 HTTP 任务与队列由 Trial 独立持有。
