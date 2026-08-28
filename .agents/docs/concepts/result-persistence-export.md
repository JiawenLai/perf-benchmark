# RequestResult 之后：统计、持久化、导出

> 从 Attempt 产出 `RequestResult` 开始：Host 事件如何入账、指标如何计算、投影何时生成、报表/导出/远程 Sink 如何投递。  
> 上接：[`request-runtime-protocol.md`](request-runtime-protocol.md)（打流 / 协议 / 调度）。  
> 再上：[`canonical-to-request-body.md`](canonical-to-request-body.md)。  
> 图：本地 `archify/result-persistence-export.html`（生成图，不入库）。

## 1. 总览

压测结果路径分四层，**不要混成一步「写个 CSV」**：

```text
RequestResult
  → Host EventEnvelope
  → PersistedFactIngestion（WAL + 有界队列）
  → 可变 Facts DB（request_results / metric_samples / …）
  → ResultProjector（trial/run）
  → 不可变 projection-*.sqlite3（metric_points / trial_windows）
  → Reporter / Exporter / Result-Sink
```

| 层 | 权威性 | 时机 | 典型产物 |
|----|--------|------|----------|
| 在线事实 | 权威原始事实 | 打流过程中 | `*.db` 内 `request_results`、`metric_samples` |
| 在线缩略 | **非**正式分位数 | 打流过程中 | `OnlineMetricsReducer` 均值（诊断） |
| 正式投影 | 权威统计口径 | Trial/Run 结束 | `projection-*.sqlite3` 的 P50/P99、窗口吞吐 |
| 投递 | 只读渲染/外发 | Post-run / CLI sync | console、csv/html/xlsx、MySQL |

底座拥有：事件、入账、公式、占用率、投影、报表查询面。  
Delivery / Observation Plugin 只做渲染、外发或旁路观测，**不改写事实口径**。

---

## 2. 持久化：事件 → WAL → SQLite

### 2.1 发布

`EventPublisher`（`engine/events.py`）把 Attempt 结果封成 `EventEnvelope`：

- `RequestCompleted` / `RequestFailed` / `RequestCancelled`
- Session / Arrival 等相关事件
- Critical sink：`OnlineMetricsReducer.feed` + `PersistedFactIngestion.ingest`  
  （接线见 `application/phase_execution.py`）

### 2.2 入账与剥离

`PersistedFactIngestion`（`results/ingestion.py`）：

1. **`_persisted_event`**：写入前剥掉 `generated_text`、完整 input；错误信息脱敏  
2. **`fact_event_ids`**：幂等账本  
3. **`fact_wal`**：耐用待写缓冲；容量 ≈ `queue_size + batch_size`，满则 `FactIngestionBackpressure`  
4. **`asyncio.Queue`**：内存批处理队列（默认 `queue_size=1000`）  
5. 批量 `_write_batch`：写入事实表后删除对应 WAL 行  

崩溃恢复：`start()` 把未提交 WAL 重新入队。

### 2.3 落库写什么（按 Attempt）

表权威：`results/schema.py`（`perf-benchmark-results-v12`）。

| 写入 | 说明 |
|------|------|
| `request_results` | 身份、outcome、时间戳、token 数、cancel/retry 元数据 |
| `itl_ns_json` | token 间隔列表（派生） |
| `token_offsets_json` | 落库固定为 `"[]"`（绝对值不保留） |
| `metric_samples` | 非 warmup 成功请求的 E2E/TTFT/TPOT/… 样本行（ITL 不走此表） |
| `logical_requests` | 逻辑请求级计数 / retry_count |
| `arrival_facts` / `session_*` | 调度与会话事实 |

**明确不落权威库**：prompt/messages、`generated_text`、embedding 向量、媒体 payload、凭证。

### 2.4 运行期内存 vs 磁盘

- 内存：有界队列 + 在飞 Attempt（见运行时文档）  
- 磁盘：Facts DB **随 Attempt 行数增长**（预期）；正文不堆盘  

---

## 3. 统计：公式、窗口、投影

### 3.1 在线（非正式）

| 组件 | 作用 |
|------|------|
| `request_metric_samples`（`formulas.py`） | 从单个 `RequestResult` 算出样本点 |
| `OnlineMetricsReducer` | 运行均值/min/max/计数；**不算 P50/P99** |
| Telemetry / Prometheus | 旁路观测，**不是**结果事实权威 |

### 3.2 正式公式（`FORMULA_VERSION = "7"`）

| 能力 | 函数/模块 | 产出 |
|------|-----------|------|
| 单请求样本 | `request_metric_samples` | E2E、TTFT、TPOT、prefill/decode 吞吐、ITL |
| 分位数 | `discrete_distribution` / `inverted_cdf` | n、均值、std、**p1…p99** |
| 测量窗口 | `measurement_window_bounds` | overall、last30s、drop_first_20pct、steady_* |
| 吞吐窗口 | `workload_throughput_windows` | 窗口内 rps / token rate |
| 占用率 | `occupancy.project` | 闭环节拍（fixed-concurrency / fixed-active-sessions） |
| 重复试验 | `aggregate_repetitions` | sweep-point 级聚合 |

### 3.3 投影时机

| 何时 | 做什么 | 产物 |
|------|--------|------|
| 打流中 | 写 raw facts + `metric_samples` | 可变 `*.db` |
| Trial 结束（观察/调参路径） | `ResultProjector` `scope=trial` | `result-projections/projection-*.sqlite3` |
| Run 结束 | `complete_run_facts` → `scope=run`（含 repetitions） | 同一投影制品；可选 `result_outbox` |
| CLI export / `sync` | 复用或重建投影后投递 | 文件 / MySQL / 审计库 |

`TrialProjection.project`（`results/projection.py`）把窗口分布写入 `metric_points`，并判定 goodput / SLO / `trial_qualified` 等。

**P50/P99 的权威位置是投影制品**，不是在线 reducer。

---

## 4. 导出与投递

### 4.1 编排

`application/run/benchmark.py`：

```text
LoadExecutor → PersistedRunFactsRef
  → ResultProcessor → ResultProjectionRef
  → ProjectionPostProcessor
       ├─ reporter*  → 控制台报告
       ├─ exporter*  → csv / html / xlsx / requests-csv
       └─ result-sink → MySQL（或写入 outbox，CLI sync 重试）
```

### 4.2 Delivery Plugin（薄适配）

| 插件 | 契约 | 产物 |
|------|------|------|
| `console-reporter` | `reporter` | 终端汇总 |
| `csv-exporter` | `exporter` | Trial / 对比 CSV |
| `html-exporter` | `exporter` | HTML 报告 |
| `xlsx-exporter` | `exporter` | XLSX |
| `requests-csv-exporter` | `exporter` | 按请求明细 CSV |
| `mysql-result-sink` | `result-sink` | `benchmark_runs` / `benchmark_trials` |

契约类型：`ExporterDefinition` / `ReporterDefinition` / `SinkDefinition`（`plugins/host/contracts.py`）。
底座查询面：`ReportService` / `ReportQueryService`（`results/reports.py`）；执行：`execute_export`、`ProjectionPostProcessor`。

远程失败：事实写入 `result_outbox`，`perf-benchmark sync` 重试，不回头改投影口径。

### 4.3 Observation（旁路）

| 插件/组件 | 角色 |
|-----------|------|
| `prometheus-telemetry` | 时序导出 |
| `bottleneck-analyzer` | 事后只读分析 |
| `TelemetryCollector` | 有界队列；满则丢；**非**事实权威 |

---

## 5. 中间产物与队列

### 5.1 类型链

```text
RequestResult
  → EventEnvelope
  → _PersistedRequestResult（剥离后）
  → fact_wal / asyncio.Queue
  → request_results + metric_samples + …
  → ResultProjectionRef（projection-*.sqlite3）
  → Report 文件 / MySQL 行 / result_outbox
  → post-process.sqlite3（投递审计）
```

### 5.2 队列 / 通道

| 名称 | 位置 | 载荷 |
|------|------|------|
| `EventPublisher` | engine | Host Events |
| `PersistedFactIngestion.queue` | ingestion | 事件信封 → 批写 |
| `fact_wal` | SQLite | 耐用待提交 |
| Telemetry `_queue` | telemetry | `TelemetrySample`（可丢） |
| `result_outbox` | SQLite | 远程投递信封 |

---

## 6. 底座 vs Plugin 接缝

| 职责 | 归属 | 为什么 |
|------|------|--------|
| 入账 / WAL / schema | 底座 | 事实权威与幂等必须单一 |
| 公式 / 窗口 / 占用 / 投影 | 底座 | 统计口径版本化（`FORMULA_VERSION`） |
| Reporter / Exporter / Sink | Delivery Plugin | 只换「怎么呈现/外发」 |
| Telemetry / Analyzer | Observation Plugin | 旁路，不影响合格判定 |
| 改写 P50 算法于导出插件内 | **禁止** | 会导致同一次 run 多口径 |

---

## 7. 和「全量存储」的边界

| 问题 | 答案 |
|------|------|
| 全量存对话正文？ | **否** |
| 只存一个全局平均数？ | **否** |
| 实际？ | **每 Attempt 测量事实 + 样本** → 投影成分位数/吞吐 → 导出只读视图 |

磁盘会随 Attempt 增多；那是事实库增长，不是 prompt/completion 归档。

---

## 8. 关键文件索引

| 主题 | 路径 |
|------|------|
| 入账 / WAL | `perf_benchmark/results/ingestion.py` |
| Schema | `results/schema.py` |
| 公式 | `results/formulas.py` |
| 投影 | `results/projection.py`, `result_projection.py`, `run_projection.py` |
| 占用 / 重复 | `results/occupancy.py`, `repetitions.py` |
| 在线缩略 | `results/reducer.py` |
| 报表 / 导出 | `results/reports.py`, `export_execution.py`, `projection_post_process.py` |
| 编排 | `application/run/benchmark.py`, `application/execution/result_processor.py` |
| Delivery | `plugins/delivery/*` |
| Observation | `plugins/observation/*` |
| Outbox 重试 | `cli/commands/sync.py` |

---

## 9. 文档边界

| 文档 | 覆盖 |
|------|------|
| `canonical-to-request-body.md` | Canonical → HttpRequest |
| `request-runtime-protocol.md` | HttpRequest → RequestResult（协议/调度/retry） |
| **本文** | **RequestResult → 事实 → 投影 → 导出** |
