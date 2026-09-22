# 主线性能验证工具

这里只保留当前生产实现的性能验证入口及其依赖，不保留替代生产架构的实验后端。

| 文件 | 用途 |
| --- | --- |
| `client_saturation.py` | raw/single/multi/full/hook 负载、准确性、取消、队列故障与清理检查；生产后端为 `native-rust` |
| `client_saturation_server.go`、`clock/`、`go.mod`、`go.sum` | 独立 Mock 服务端及与 Python/Rust 同源的时钟，用于同条件对照 |
| `raw_http.py` | 独立 aiohttp HTTP 参考客户端；raw 在负载时钟前准备一份不可变 fixture 正文，重复发送；生产场景仍逐 Attempt 准备 |
| `process_probe.py` | 采集整个 Python/Rust 进程的 CPU/RSS；历史 Worker 对照使用 host + worker 总量 |
| `preparation.py` | 测量当前 Loader、Normalization、Selector 和 Session 准备耗时 |
| `observation.py` | 观测开启/关闭及基线版本的配对性能比较 |
| `request_timeline.py` | Trace 与时间线查询干扰的配对比较 |
| `results_refresh.py` | 基准期间访问真实结果查询服务，测量查询干扰 |
| `reports/` | 验证文档引用的原始数据、源码 hash 和覆盖率记录 |

历史 Go 执行器报告继续作为 Rust 替换和测量结论的证据保留；文件名中的 Go 不代表当前生产后端。
`result_process.py` 实验及 `--result-process` 入口已删除。旧结果进程报告对应历史实验，不代表当前能力。

功能与故障验证：

```bash
uv run pytest tests/performance/test_client_saturation.py tests/observation/test_comparison.py
```

显式机器性能验收（独占测量时段，不与构建或其他测试并行）：

```bash
PERF_BENCHMARK_PERFORMANCE_GUARDRAILS=1 uv run pytest tests/performance/test_client_saturation.py
```

功能测试通过不等于性能门槛通过；不修改负载、吞吐/延迟阈值或失败判定来使结果通过。

## 本轮清理验证（2026-09-15）

删除结果进程原型及其 17 项专属测试后，全量测试 1,015 passed / 14 skipped，无 warning。
Executor Python 执行链综合覆盖率 94.44%，通过既有 90% 门槛；主线基准与观测比较测试 30 passed / 1 skipped。
`uv lock --check`、`ruff check benchmarks` 和 `git diff --check` 通过。

当前进程内扩展的验收记录见 [Executor 批量交接验证](../docs/executor-batch-validation.md)；[首次 PyO3 验证](../docs/executor-pyo3-validation.md)保留为历史对照。

逐 Attempt 结果交付及异步正文清理的最新行为与同条件配对数据见
[独立交付验证](../docs/executor-independent-delivery-2026-09-22.md)。

后续性能问题诊断与修复见 [性能验收修复记录](../docs/executor-performance-fix-validation.md)。记录中的 `request_preparation` 明确区分 raw 的 `trial-fixture` 和生产场景的 `per-attempt`；raw 是预准备 HTTP 对照，不代表生产 Pipeline 的正文准备成本。既有 raw/full 正文 hash 校验和性能门槛不变。
