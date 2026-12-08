# 主线性能验证工具

这里保存生产实现的性能验证入口及其依赖。当前 C1000 数据通路计划另有明确标记的隔离诊断原型，
它们不属于产品后端，不能以诊断结果声明正式压测成功。

| 文件 | 用途 |
| --- | --- |
| `client_saturation.py` | raw/single/multi/full/hook 负载、准确性、取消、队列故障与清理检查；生产后端为 `native-rust` |
| `client_overhead.py` | 固定 mock（TTFT 50 ms、ITL 10 ms）下的客户端开销校准；报告可标注并扣除开销，正式 TTFT/ITL 时钟不变 |
| `response_inspector.py` | OpenQA 直连本机 SSE Router，比较关闭和开启响应检查的三对运行 |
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
当前仍使用 Go 编写独立 Mock 服务端；`client_saturation.py` 和 `execution_workers.py` 的验证入口会调用
`go build`，运行这些测试需要 Go 工具链。产品的请求执行链路是 Python + Rust，部署运行不需要 Go。
`result_process.py` 实验及 `--result-process` 入口已删除。旧结果进程报告对应历史实验，不代表当前能力。

客户端开销的功能正确性和本轮客户端连接释放由普通测试检查，真实时间性能验收单独启用：

```bash
uv run pytest tests/runtime/test_client_overhead.py
PERF_BENCHMARK_PERFORMANCE_GUARDRAILS=1 uv run pytest -s tests/performance/test_client_overhead.py
```

普通测试保持 C1/C1000 的真实请求执行，检查全部请求成功、TTFT/ITL 样本数量、阶段统计关系、
正式指标标注，以及关闭后源端口在既有 5 秒预算内释放；不会先以性能判定阻断端口检查。
时间与统计公式的边界通过确定性时间戳测试验证，不以开发机能否稳定调度到 1 ms 内判定公式正确性。

macOS 的 `kern.ipc.somaxconn` 低于 1000 时，普通测试跳过请求完整性和连接释放检查的两个 C1000 参数项。
Mock 请求的 `listen(4096)` 受该系统上限约束，C1000 的建连突发可能造成连接重置。
可以用 `sysctl -n kern.ipc.somaxconn` 查看当前值，有管理员权限时可用
`sudo sysctl -w kern.ipc.somaxconn=4096` 临时调高。再次运行普通测试时会重新检查上限，
达到 1000 即自动执行 C1000。测试结束后可将该设置恢复到原值。显式性能验收和独立校准命令仍会执行所选并发级别。

显式性能验收继续使用原门槛，不提高数值：C1 的 TTFT/ITL p50 误差绝对值均 < 1 ms；
C1000 的 TTFT p50 误差 < 28 ms、ITL p50 误差绝对值 < 28 ms。它们是本工具的本地性能预算，
不是第三方测量得出的通用准确性标准。启用后，失败仍使测试失败，完整报告写入测试输出。
执行时保留输出，避免与构建或其他测试同时测量。

### 日常验证与性能失败收口

日常开发使用默认功能测试入口，保持实时性能开关关闭。涉及收流热路径、并发能力或明确性能验收时，
才执行相应的实时验收；固定目标压测机、空闲测量时段及改动前后版本，并预先确定轮数。
当前 Mac 的 C1000 偶发 IP 交付等待及门槛评估见[问题记录](../docs/c1000-latency-issue-2026-10-21.md)，
无关任务直接复用该证据，不从头重跑数百轮或继续追加内核探针。

默认执行一次完整现有验收入口，并把完整输出保存到新目录：

```bash
capture_dir="$(mktemp -d "$PWD/benchmarks/reports/client-overhead-acceptance.XXXXXX")"
PERF_BENCHMARK_PERFORMANCE_GUARDRAILS=1 uv run pytest -s tests/performance/test_client_overhead.py \
  > "$capture_dir/pytest.log" 2>&1
```

失败后保留该次失败判定与日志，先报告未达标的指标和环境；有新的可证伪假设时，才增加对应对照。
已有对照足够时直接引用，不重复采集相同证据。持续定位由用户明确指定范围，不重跑到通过。
若当前没有合适的性能验收环境，相应结论保持“未验收”；不把默认功能测试通过当作性能通过，
也不把该问题重新绑定为无关功能工作的交付前置条件。正式计时、请求事实和既有门槛保持不变。

[vllm-bench 固定版本的上游实验](https://github.com/vllm-project/vllm-bench/blob/f3131823f167aa1e6f31a48be1ae15a18667a534/bench-overhead/README.md)
报告的是 C1000 **平均 TTFT 误差**：Python 为 294.42 ms，Rust 为 28.08 ms；并非 Python 28 ms、
Rust 0.15 ms。该实验使用 4 核 x86_64 Linux VM、输出长度 100，与本地 4 个内容事件的 Mock 不同。
这些均值只作为带来源的实验参考，不用于定义本地 p50 TTFT 或 ITL 门槛，也不宣称同条件胜出。
本地预算未通过只表示该 p50 预算未满足。开发主机上尚未修复的 IP 交付等待见
[问题记录](../docs/c1000-latency-issue-2026-10-21.md)；它不改写正式 TTFT/ITL/TPOT/E2E，
本校准也不声称该主机根因已经修复。

客户端间隔使用统一输出行的 index 0（`received_ns`）。行形状是
`(received_ns, delta_chars, output_components)`，index 1 的 `delta_chars` 不是时钟。
不符合该形状的样本记入带请求 id 的 `failure_samples`，不改写其他请求的实测值。
`server.connections_seen` 只计当前级别从 warmup 开始新接受的连接，不含更早级别。
`warmup_failed` / `warmup_failure_samples` 单独保留预热完整性失败；`failed` / `failure_samples`
仍只统计正式阶段。任一阶段失败都会令 `performance_gate.passed` 为 false，并使校准 CLI 非零退出。
预热样本不进入正式 TTFT / ITL 的窗口、分布或分母。
`server.warmup_requests` 和 `server.requests` 分别统计两阶段已完成四个 content emit 的记录数，
不代表 HTTP 成功数。记录在发送 `[DONE]` / EOF 前发布；尾部写入失败时保留 emit 事实，
客户端失败仍使完整性判定失败。

校准命令可以独立保存完整报告，正式 TTFT/ITL/E2E 不作校准扣减：

```bash
uv run python -m benchmarks.client_overhead --output benchmarks/reports/client-overhead.json
```

当前输出为 `client-overhead-calibration-v2`：顶层 `performance_passed` 和各级别
`performance_gate` 明确表示性能验收结论；`failed`、样本数量与服务端记录用于检查请求完整性。
命令在性能不通过时保存报告并以非零状态退出。普通测试通过不代表显式性能验收已经通过。

校准输出的 `ttft_phase_ms` 进一步拆分两段诊断时间：`request_start_to_mock_origin`
从原生请求开始到 Mock 完整解析请求并开始安排响应，包含可能的建连、请求传输和服务端分派等待；
`first_emit_marker_to_client_read` 从 Mock 首个完整 chunk 写入后的时间标记到客户端首次读取。
后者可能为负数，因为客户端可能在 Mock 记录发送标记前已经读取，不截断为零，也不把它称为纯网络延迟。
两段使用与原生执行器同源的进程单调时钟，均复用已有时间戳，不新增收流打点。
逐请求两段之和等于已有的客户端 TTFT 减 Mock 首包标记时间；汇总后的均值仍可相加，分位数不能直接相加。
这些字段仅辅助定位延迟，不修改正式 TTFT/ITL、校准误差或 C1/C1000 验收门槛。
分段统计与原 TTFT 使用相同的成功且首包证据完整的请求分母，失败数仍单独保留。

校准结束时先由 Mock 发送 FIN 并等候对端 EOF，再关闭原生连接池，避免由客户端主动关闭而积累
`TIME_WAIT`。关闭文件描述符不等于内核已同步释放端口；端口回归检查在既有 5 秒清理预算内
等待端口可重新绑定，以识别持续占用。这个等待发生在校准测量结束后，不进入延迟公式或性能门槛。

功能与故障验证：

```bash
uv run pytest tests/performance/test_client_saturation.py tests/observation/test_comparison.py
```

显式机器性能验收（独占测量时段，不与构建或其他测试并行）：

```bash
PERF_BENCHMARK_PERFORMANCE_GUARDRAILS=1 uv run pytest tests/performance/test_client_saturation.py
PERF_BENCHMARK_PERFORMANCE_GUARDRAILS=1 uv run pytest -s tests/performance/test_client_overhead.py
```

功能测试通过不等于性能门槛通过；不修改负载、吞吐/延迟阈值或失败判定来使结果通过。

## OpenQA 响应检查对照

在空闲机器上从仓库根目录执行。目录须为空，追加 `--smoke` 只检查一次关闭组。

```bash
uv run python -m benchmarks.response_inspector --output "$(mktemp -d /tmp/openqa-inspector.XXXXXXXX)"
```

按关/开、开/关、关/开运行。每轮新建客户端进程，以并发 16 循环发送仓内
`examples/openqa-sample.yaml` 的同一问题共 512 次。Router 与 Judge 各自在独立进程
监听回环地址。Router 在首段前等待 50 ms，之后每段前等待 10 ms，共 16 段，
按模拟 usage 报 16 个输出 token。Judge 核对完整正文后固定判为通过。
这些等待是模拟参数，实际时延取自正式 ResultReader 的 Trial overall 窗口。

`plan.json` 保存固定计划，各轮目录保留配置、日志、SQLite、检查摘要和测量结果。
`summary.json` 汇总逐轮数据和各组三次的中位数。任一轮出错则非零退出并跳过中位数。
`workload_rps` 单位为请求/秒，`workload_completion` 为输出 token/秒。延迟统一为 ms。
覆盖率为 0 到 1，关闭组不适用。`client_wall_s` 和 `client_cpu_s` 覆盖 Coordinator
执行全程，含准备和收尾，CPU 计入已回收子进程。`client_tree_peak_mib` 每 50 ms
采样客户端进程树的 RSS 总和，包含启动与结果读取，可能重复计入共享页。两项资源
统计均排除 Mock 服务。这个短测只能衡量本机模拟负载下的变化。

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
