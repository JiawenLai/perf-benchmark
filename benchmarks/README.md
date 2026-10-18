# 主线性能验证工具

这里保存生产实现的性能验证入口及其依赖。当前 C1000 数据通路计划另有明确标记的隔离诊断原型，
它们不属于产品后端，不能以诊断结果声明正式压测成功。

| 文件 | 用途 |
| --- | --- |
| `client_saturation.py` | raw/single/multi/full/hook 负载、准确性、取消、队列故障与清理检查；生产后端为 `native-rust` |
| `client_overhead.py` | 固定 mock（TTFT 50 ms、ITL 10 ms）下的客户端开销校准；报告可标注并扣除开销，正式 TTFT/ITL 时钟不变 |
| `client_saturation_server.go`、`clock/`、`go.mod`、`go.sum` | 独立 Mock 服务端及与 Python/Rust 同源的时钟，用于同条件对照 |
| `raw_http.py` | 独立 aiohttp HTTP 参考客户端；raw 在负载时钟前准备一份不可变 fixture 正文，重复发送；生产场景仍逐 Attempt 准备 |
| `process_probe.py` | 采集整个 Python/Rust 进程的 CPU/RSS；历史 Worker 对照使用 host + worker 总量 |
| `preparation.py` | 测量当前 Loader、Normalization、Selector 和 Session 准备耗时 |
| `observation.py` | 观测开启/关闭及基线版本的配对性能比较 |
| `request_timeline.py` | Trace 与时间线查询干扰的配对比较 |
| `results_refresh.py` | 基准期间访问真实结果查询服务，测量查询干扰 |
| `native_driver.py` | Python 驱动的原生最小入口；不能当作纯 Rust 或正式 Run 上限 |
| `result_pipeline.py`、`result_owner.py`、`result_storage.py` | 校准事实回放、单 owner 消费、完整 schema 存储容量隔离 |
| `process_results.py`、`execution_diagnostics.py` | 新计划的诊断原型与采样；不加入产品配置/Coordinator |
| `execution_workers.py` | 同一个 fixture 窗口的 1/2/4 执行进程隔离实验；丢弃结果，不作为完整容量验收 |
| `external_load.py` | 可选 Locust/JMeter 对照；相同正文、窗口与响应校验，保留失败及资源采样；不增加产品依赖 |
| `reports/` | 验证文档引用的原始数据、源码 hash 和覆盖率记录 |

历史 Go 执行器报告继续作为 Rust 替换和测量结论的证据保留；文件名中的 Go 不代表当前生产后端。
`result_process.py` 实验及 `--result-process` 入口已删除。旧结果进程报告对应历史实验，不代表当前能力。

客户端开销校准（对照 vllm-bench 记载的 conc=1000 Python TTFT 约 +28 ms）：

```bash
uv run python -m benchmarks.client_overhead
uv run pytest tests/runtime/test_client_overhead.py
```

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

C1000 当前证据、命令、失败轮次与未完成项目见 [数据通路报告](../docs/c1000-data-path-2026-09-29.md)。

执行分片、Locust/JMeter 对照和请求补充采样见
[执行拓扑验证](../docs/execution-topology-2026-09-29.md)。外部工具仅比较完整 HTTP 请求，
不提供本项目的 TTFT/ITL、Attempt/Turn 持久化或正式压力资格。


## 身份分布校准

正式 Coordinator 使用父级身份和执行序号生成 Trial、Session、Turn ID；领域模型要求显式 ID。
旧 `client_saturation` 直接构造对象，使用随机 ID。为保留原案例，基准默认仍为 `--identity-mode random`；
`--identity-mode prepared` 匹配正式 ID 规则，但仍是执行链基准，不包含完整数据准备。
两组应分别记录，不将切换身份规则产生的变化归为消费链提速。

```bash
uv run python -m benchmarks.client_saturation --scenario full --concurrency 1000 --chunks 4 --rate 20 --warmup 5 --duration 20 --identity-mode prepared --json
uv run python -m benchmarks.result_owner --requests 30000 --batch-size 100 --identity-order prepared
```

`--result-owner process`、`--writer-batch-size`、`--sqlite-checkpoint-pages` 等是隔离诊断选择，
不改变正式运行配置。`--cprofile` 是侵入式调用剖析，不用于正式吞吐/延迟评分，
也不提供 GIL 等待或逐线程 CPU 归因。HTTP 记录包含当前源文件及原生扩展摘要。

结果消费/提交水位、跨帧输出组批与进程内单 SQLite writer 重叠实验见
[结果进程验证](../docs/result-watermarks-2026-09-29.md)。短测改善不代表持续容量达标；
该报告保留 120 秒未通过轮次，正式 Coordinator 尚未切换。

`result_storage` 测量当前 Saver 的完整写入，包括定义查询、编码、事务、索引和触发器。
`--streaming --requests 1000000` 流式生成完整事实，执行精确 Trial 聚合收尾并记录分页、RSS、Metrics 临时磁盘与清理；
完整回放时间包含事实生成，不将其混作预生成事实的消费者容量。归一化后 ID 属于事务，已删除预编码 SQL 和 `--sqlite-sql-mode` 旁路。
`--page-size 4096/8192/16384` 只作用于新建的临时诊断数据库，`--identity-order prepared` 与执行 ID 对齐。
比较页面时用 `--checkpoint-pages` 保持相同字节阈值，例如 4 KiB × 8192 页与 8 KiB × 4096 页。
`client_saturation --writer-diagnostics` 另外在 Run 结束后读取 SQLite `dbstat`，报告表/索引的有效载荷与空闲页面字节；
不在 HTTP 测量窗口扫描数据库。

紧凑指标、页面布局、三对交替与控制组的全部记录见
[结果编码与页面验证](../docs/result-encoding-2026-09-29.md)。

## Schema19 结果/过程分离

`result_changes`历史已删除，`read_updates`按当前行修订号有界补读。
输出事件诊断不计入正式SQLite结果；空间报告包括SQLite/索引/WAL、Metrics临时峰值与HTML。
`result_storage --streaming`同时验证全部Session/Turn/Attempt数量、精确聚合、临时清理、
完整修订号补读与40个分页位置；该离线规模测试不能替代HTTP资格或一周运行验收。
复现入口及各项通过状态见[分离验收](../docs/result-process-separation-2026-09-30.md)。
