# 现有监控补齐与长稳运行 Implementation Plan

交付说明（2026-11-12）：本页保留原开发工作区的计划与执行快照，验证数字不是更新主分支合并树的回归结果。用户随后已授权本任务 commit、提交 PR 并合并；下文未授权记录仅描述早期阶段。

最终范围更新（2026-11-12）：用户选择“都做短测兼容验证”。SGLang、vLLM 的短测兼容闭环均已完成；24h 准备已停止，相关未勾选项仅表示没有长稳证据，不再属于本次待交付。

执行更新（2026-11-12）：HM、统计筛选下推、80,000 点显式边界、密集图表、Task 回收及 occupancy 有序索引/有界读取已实施。A/B/C 功能审查通过；完整本地验证为 **3556 passed、51 skipped、2 deselected，执行链综合覆盖率 93.65%，无 warning**，前端 427 项及 build、Rust 必需检查通过。

SQLite/Parquet 同源 69,128 点及恰好 80,000 成功/80,001 拒绝已验证；浏览器覆盖精确悬停与迟到桶替换。实际隔离 Grafana 已保存新 UID、渲染并验证数据卷重建后仍可读；现有共享实例仅 Viewer，其保存验收仍未完成。已勾选项只代表对应功能/验证证据；最终批准范围覆盖早期三份文档，旧操作提案不新增验收门槛。合成全天桶与短时浏览器诊断不等于 24h 性能通过。

用户随后已授权独占远端测试机和部署所需服务，该范围覆盖早期不部署/不使用被测 GPU 的限制，当时尚未授权 commit/push。固定 C2/RPS1 的 8 格短矩阵已执行，C2、worker=2 质量容量失败，该轮 Windows 连续主机资源采样缺失；后续 worker=3 两个 checker 各 618/618 完整，queryoff/queryon 各 120 个请求完成，新采样器全程 94 条记录完整。原失败保留，24h 未启动。完整失败和未验收项见 [实施与验证报告](../../long-run-quality-validation-2026-11-11.md)。

原始状态依据保存在本地 `.superpowers/sdd/2026-11-11-long-run-monitoring-quality-design/` 的 `completion-B-report.md`、`completion-B-review.md`、`completion-C-report.md` 和 `completion-C-review.md`，不随仓库交付。可交付的验证摘要及失败边界见 [实施与验证报告](../../long-run-quality-validation-2026-11-11.md)。

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. 实施计划形成时未获 commit/push 授权；后续交付以用户最新明确授权为准。

**Goal:** 在一次持续一天的固定并发/RPS 压测中，原生前端简单展示关键监控，全部指标可通过现有 Grafana 创建面板；补齐 HM 并修复已知长跑资源增长路径。

**Architecture:** 保持 Metrics → Saver → SQLite/Parquet → ResultReader 的正式结果链路。时间序列继续使用现有 10 秒桶；查询筛选下推、容量有界、显示保留原始点。调度和统计优化保持原请求事实与计算语义。

**Tech Stack:** Python、asyncio、DuckDB、SQLite、PyArrow/Parquet、React、D3、Grafana/Infinity。

**Spec:** [需求与实施总计划](../specs/2026-11-11-long-run-monitoring-quality-design.md)。

## Global Constraints

- 保留八个 Stage 与 `Run -> Trial -> Session -> Turn`；不新增监控系统、20 分钟分段框架、并行结果数据库。
- 原生前端只做运行状态和关键趋势，不新增任意查询/面板编辑器或复杂分析；所有指标的完整访问和自定义展示由现有 Grafana 承担。
- Grafana 全指标覆盖按目录、统计量、窗口、作用域、单位和可用时机验收；不能把仅终态可用的值伪造成实时序列。
- Metrics/Saver 各 8,192 条记录、每批最多 100 条、首条后最多 100ms；核心事实不丢弃。
- 正式公式、单位、统计分母、unknown、失败和取消事实不变。
- SQLite/Parquet 保留与封存遵循现有契约，不增加 migration 或兼容 wrapper。
- 工作区已有前端、SQLite 及测试改动；实施前记录差异，禁止覆盖无关变更，禁止未经授权提交或推送。
- 修改公共能力阅读 `docs/code-size.md`；核心 11,000 物理行是软提示，不得搬代码规避。
- 实施前阅读 `docs/plugin-runtime.md`、`docs/request-analysis.md`、`docs/observation.md`、`docs/tiered-result-storage-design-2026-09-30.md`。

## Review Focus

1. 最后一个请求很晚才完成：旧时间桶应回填，不被只追加新点的读取漏掉；任务 1、2 验证。
2. 24h 恰好跨桶、多 Trial 或多统计超过容量：不静默截断，不误报完整；任务 2 验证。
3. Task 完成与取消/故障同时发生：异常被观察，资源恰好释放一次；任务 4 验证。
4. 同一时间戳多个 occupancy 变化、窗口之前已有并发：时间加权值与稳态窗口不变；任务 5 验证。
5. 目录指标没有原生图表、只在收尾生成或未配置采集：Grafana 仍可查询其值或明确状态，不能遗漏；任务 6 验证。长读事务、溢写或封存空间不足的事实保留由任务 7 验证。

## 文件职责

| 文件/目录 | 改动职责 |
| --- | --- |
| `plugins/metrics/standard/timeline.py` | 发布 HM，继续复用分布公式。 |
| `pipeline/contracts/results.py`、SQLite/Parquet Reader | 统计筛选下推和有界查询。 |
| `app/results/queries.py` | 参数验证、单指标查询容量、完整性错误。 |
| `frontend/src/SceneCharts.tsx`、显示偏好 | 简单关键趋势和已有统计选择；不扩展通用面板能力。 |
| Grafana JSON、现有 Results API、指标访问文档 | 全指标可查询与可配置，复杂展示交给 Grafana。 |
| `frontend/src/D3Chart.tsx` | 密集折线 DOM 上界。 |
| `pipeline/scheduling/mechanics.py` | 活跃 Task 管理和异常收口。 |
| `plugins/metrics/standard/distribution_calculations.py`、`backend.py`、`windows.py` | occupancy 局部查询和有界收尾。 |
| 新增 `benchmarks/long_run_resources.py` | 资源采样、受控负载矩阵与完整证据产物；不成为正式指标来源。 |

表中 Python 路径均相对 `perf_benchmark/`，其余相对仓库根目录。

## Task 1：把 HM 接入现有实时统计

**Files:**
- Modify: `perf_benchmark/plugins/metrics/standard/timeline.py`
- Modify: `frontend/src/SceneCharts.tsx`、`frontend/src/display-preferences.ts`、`frontend/src/pages/Preferences.tsx`
- Modify: `deploy/observation/overview.json`
- Test: `tests/metrics/test_timeline.py`、`frontend/tests/run-scene.test.tsx`

**Interfaces:**
- Consumes: `DistributionCalculations._distribution_points(..., statistics=...)` 现有 HM 计算。
- Produces: 既有 `MetricSeries` 中的 `decode_throughput/hm`，不新增指标名或另一套公式；HM 仅提供给支持它的吞吐指标。

- [x] 添加行为测试：两个有效请求 decode 为 100、10 tok/s 时同桶 AM=55、HM=200/11；缺 usage 不填零；迟到请求完成后替换旧桶。
- [x] 运行 `uv run pytest tests/metrics/test_timeline.py`，确认新增 HM 发布断言在修改前失败。
- [x] 将 `hm` 加入既有时间序列统计集合，保留 `_distribution_points` 的非正样本不可用规则；前端和 Grafana 同步提供 HM 选项，非吞吐指标不伪造 HM。
- [x] 前端测试选择 HM 后查询参数和图例正确，已有 AM/P90/P95/P99 保持；运行后端测试及 `npm --prefix frontend test -- tests/run-scene.test.tsx`。
- [x] 更新 `docs/observation.md`：10 秒开始时间桶、有效样本、晚到回填、最终窗口与实时桶区别。

## Task 2：使完整 24h 正式曲线可查询

**Files:**
- Modify: `perf_benchmark/pipeline/contracts/results.py`
- Modify: `perf_benchmark/plugins/saver/sqlite/__init__.py`、`parquet_reader.py`
- Modify: `perf_benchmark/app/results/queries.py`
- Test: `tests/saver/test_metric_storage.py`、`tests/observation/test_results_service.py`

**Interfaces:**
- Extend: `ResultReader.metric_series(run_id, *, trial_id, metric, start_ns, end_ns, statistics: Collection[str] | None = None, limit: int = 10000) -> RecordPage`。
- `statistics` 为 SQL 筛选条件；`limit` 始终表示筛选后的总行数。
- `/series` 保持已有参数和响应结构，显式传入已验证统计项和 `limit=80000`；单指标查询最大 80,000 行。多 Trial、超长范围超限继续明确报错。

- [x] 增加固定 24h fixture：非整桶对齐起止、8,641 个相交桶、八项统计；断言首尾点、HM、缺测和所有选中统计均完整。
- [x] 添加筛选下推测试：未选择的统计量不占筛选后 count/limit；80,001 条选中结果明确超限，不能返回前 80,000 条冒充完整。
- [x] 添加 SQLite 与封存 Reader 的同源结果一致性测试，以及查询后历史桶被替换、下次刷新读到新值的测试。
- [x] 两个 Reader 在 count/limit 前筛选 `statistics`，API 保留既有时间、单位和 availability 元数据；读取/API 行为及同源边界测试通过。原修改前复现步骤是实施过程记录，不作为已通过功能的额外未完成项。
- [x] 运行 `uv run pytest tests/saver/test_metric_storage.py tests/observation/test_results_service.py`。
- [ ] 测量固定 fixture 的查询延迟、响应字节和并发刷新开销。80,000 是候选容量，不因功能通过就声明性能通过；若超预算，定位查询/显示瓶颈，不改统计定义。

## Task 3：控制全天曲线的浏览器渲染成本

**Files:**
- Modify: `frontend/src/D3Chart.tsx`、`frontend/src/SceneCharts.tsx`
- Test: `frontend/tests/d3-chart.test.tsx`、`frontend/tests/run-scene.test.tsx`
- Create: `frontend/tests/browser/long-run-monitoring.spec.ts`

**Interfaces:**
- Consumes: 原有 `/series` 精确点与现有 Plot/D3Chart props。
- Produces: 相同曲线和悬停数值；密集折线使用 path，普通连续点不再逐个生成 circle；交互点与孤立点保留。

- [x] 构造一天多统计点的组件测试：连续线的 circle 数不随所有普通样本数增长，仍保留孤立点；缺测断线、坐标值和悬停原值不变。
- [x] 运行目标测试确认当前逐点 circle 行为失败，然后实现密集折线渲染；不做正式统计抽样或分位数合并。
- [x] 保持现有可见图表加载、查询并发和缓存替换策略；每次刷新能覆盖旧桶，不无限追加浏览器数组。
- [x] 浏览器验证全程/近期切换、HM/AM/分位数选择、隐藏标签暂停查询、持续刷新和迟到回填；记录 DOM、浏览器内存及刷新耗时。
- [x] 原生页面仅呈现运行状态、关键性能曲线及必要摘要，保留完整 Grafana 入口；新增指标不自动生成原生卡片，不增加复杂配置流程。
- [x] 运行 `npm --prefix frontend test -- tests/d3-chart.test.tsx tests/run-scene.test.tsx` 与 `npm --prefix frontend run build`；新浏览器用例在现有 Playwright 配置下执行。

## Task 4：修复 RPS 无并发上限分支的历史 Task 累积

**Files:**
- Modify: `perf_benchmark/pipeline/scheduling/mechanics.py`
- Test: `tests/scheduler/test_load_models.py`

**Interfaces:**
- 保持 `run_workload(...)` 和 Scheduler 公开契约不变。
- 内部任务集合只持有尚未完成/尚需清理的任务；异常使用既有 failure/cancellation 路径收口，不引入隐式并发上限。

- [x] 使用 mock SessionRunner 反复完成大量 Session，断言任务集合回落到活动任务量，而不是与累计完成次数增长。
- [x] 覆盖任务异常、producer 同时结束、drain 期间取消、资源释放恰好一次；未 admitted 的对象不持久化为失败。
- [x] 运行 `uv run pytest tests/scheduler/test_load_models.py` 确认新增引用增长测试失败。
- [x] 替换历史 task list 管理：及时读取完成结果和回收引用，收尾等待全部仍活跃任务并传播失败。
- [x] Scheduler 行为测试通过，覆盖目标 RPS、pending、并发、停止原因及已完成 Task 引用回收。原“总创建/当前活跃/已回收数”属于诊断记录提案，不增加最终批准范围以外的计数交付门槛。

## Task 5：限制实时 occupancy 查询与收尾工作集

**Files:**
- Modify: `perf_benchmark/plugins/metrics/standard/distribution_calculations.py`
- Modify: `perf_benchmark/plugins/metrics/standard/backend.py`、`windows.py`
- Test: `tests/metrics/test_timeline.py`、`tests/metrics/test_phase_rates.py`
- Create: `tests/metrics/test_long_run_aggregations.py`

**Interfaces:**
- 保持 `_time_weighted(...)`、`finalize_trial(...)` 的输入、输出及 MetricWindow 含义。
- 桶查询仅需窗口前最后状态、窗口内变化和截断终点；同时间戳按已有次序处理。
- 最终稳态窗口采用等价分批扫描或 SQL；禁止 fetchall 后全量 Python list，也禁止迭代后重新累计完整列表。

- [x] 建立精确对照 fixture：窗口之前已有占用、窗口内无变化、同时间戳多次变化、跨界、晚到、最终归零。
- [x] 对优化前后 `_time_weighted` 数值和窗口边界逐项比较；针对长历史短窗口检查执行工作不再依赖全部前置事件。
- [x] 将查询收窄到必要状态；需要索引时用固定查询计划/测量证明收益，不先预建多个索引。
- [x] 建立碎片稳态区间、无稳态、刚好达阈值的收尾测试，移除全 Trial occupancy Python 物化。
- [x] 保留精确 ITL/请求聚合历史直到既有释放点；不把磁盘事实增长误当内存泄漏，也不为了缩盘删除正式计算所需样本。
- [ ] 运行 `uv run pytest tests/metrics/test_timeline.py tests/metrics/test_phase_rates.py tests/metrics/test_long_run_aggregations.py`；对固定负载记录优化前后 CPU/RSS、临时盘和尾延迟。

## Task 6：保证所有指标可通过 Grafana 配置面板

**Files:**
- Reference: `perf_benchmark/plugins/metrics/standard/catalog.py` 及启用 Metrics Plugin 的能力声明
- Modify as needed: `perf_benchmark/app/results/queries.py`、既有 HTTP 路由和 ResultReader 投影
- Modify: `deploy/observation/overview.json`、已有数据源配置（仅存在实际缺口时）
- Create: `docs/grafana-metric-access.md`
- Create: `tests/observation/test_grafana_metric_coverage.py`
- Extend: `tests/observation/test_results_statistics.py`、`tests/observation/test_deployment.py`

**Interfaces:**
- 复用已有 `/metrics`、`/statistics`、`/windows`、`/series` 和分组/比较查询；不另建通用元数据 API。
- 覆盖表包含 metric、statistics、scope/window、unit、source、availability/reason、可用时机、数据源/API、Grafana 示例查询；目录是核对来源，不手写另一套指标定义。
- 正式指标继续通过 Benchmark results/Infinity；Prometheus 诊断维持原采样和标签语义，不将全量请求或 timeline 窗口编码成高基数标签。

- [x] 参数化遍历指标目录与支持统计项，按适用窗口检查现有 API 能返回正式值、等待状态或 unavailable 原因；每项必须映射到 Grafana 可配置查询，缺项先产生明确失败。
- [x] 补齐实际发现的 Reader/API 投影缺口；所有已经存在的指标在 Grafana 可用，不依赖原生 React 为其新增图表。未定义实时序列的指标继续按快照/终态展示。
- [x] 记录可复制的面板配置：正式分布/吞吐、运行快照、最终窗口、分组/比较、工具/服务/GPU 诊断。保留 Run、Trial、实例、时间、统计量和单位，测试无采集/缺 usage/未完成等状态。
- [x] 在实际隔离 Grafana 中通过 Infinity 数据源创建新 UID，渲染曲线、Stat 和 Table，并核对数值与 ResultReader 一致；保存/重载及复用卷重建验证完成。共享实例仅 Viewer，未在那里保存，这是实例权限边界，不是产品功能阻断。
- [x] 自定义 Dashboard 在隔离 Grafana 数据卷完成持久化与重建验证，项目默认看板和复制配置步骤已保存在仓库；不新建前端面板编辑器。原指定共享实例保存的操作提案由已授权的隔离部署验证完成，Viewer 边界仍保留。
- [x] 运行 `uv run pytest tests/observation/test_grafana_metric_coverage.py tests/observation/test_results_statistics.py tests/observation/test_deployment.py`；保持覆盖表与目录一致，新增指标无映射时测试失败。

## Task 7：容量预算与全流程长稳验收

**Files:**
- Create: `benchmarks/long_run_resources.py`
- Create: `benchmarks/long_run/README.md`
- Extend: `tests/pipeline/test_async_writer.py`
- Extend: `tests/saver/test_sqlite.py`
- Reference: `benchmarks/tiered_result_storage.py`、`benchmarks/README.md`

**Interfaces:**
- 新验收入口编排现有公开运行入口与资源采样，消费固定 manifest；不读取可变 runtime 对象重算正式指标。
- manifest 固定版本、数据集摘要、C/RPS、输出长度/事件条件、时长、轮数、资源预算与原有性能门槛。
- 资源证据覆盖进程组、查询服务、数据库/WAL、Metrics 临时盘、封存重叠峰值，原始报告和失败记录全部保留。

- [x] 已完成最终批准范围内的存储/资源故障验证：真实 SQLite 长读/WAL 与 SQLITE_FULL、Metrics 临时盘/spill、writer 失败及既有收尾/部分结果行为测试通过。证据分别限定于引擎预算、writer 和生命周期边界，不外推为宿主物理盘填满实验；不新增宿主 ENOSPC 或全部场景组合的验收门槛。
- [ ] 先用固定短测估算每请求与每 ITL 间隔的空间成本及误差；同时计算现有监控和质量检查各自的额外预算。
- [x] 运行项目必需检查：`uv lock --check`、`uv run pytest`；相关行为无 warning。前端执行测试和 build。非执行器改动不为无关工作重跑本机 C1000 校准。
- [ ] 执行前冻结完整验收 manifest。固定并发、固定 RPS 分别做基线/候选 24h 对照，测到 Metrics finalize、Saver close、封存校验和资源退出完成。
- [ ] 同时验证实际并发、offered/admitted/completed、成功/失败/取消/重试计数、数据新鲜度、有效样本量、decode/延迟趋势。
- [x] 每个预声明单元只执行一次，失败先交付失败结论；只有新的可证伪假设才追加对应对照，不重跑到通过。
- [x] 报告明确区分功能、合成规模、真实服务、监控干扰与 24h 长稳。目标环境不可用时列出未验收项，不推断通过。

## 当前验收边界

- Task 2 的读取/API 功能已完成，不因缺少原步骤的一份 RED 日志标为未完成；完整查询延迟/响应字节/并发刷新开销及预算结论仍待资源报告收口。
- Task 3 的浏览器证据为 headless Chromium 与模拟响应，隐藏状态通过 `document.hidden`/visibility event 模拟；DOM、瞬时 JS heap 与短时刷新采样已保存，不外推真实后台标签页或 24h 常驻。
- Task 5 的精确值、工作量、索引计划和分批收尾验证完成；同负载 CPU/RSS、临时盘与尾延迟的完整资源/性能验收仍未完成。
- Task 6 的实际隔离 Grafana 保存、渲染及持久化已完成。共享实例 Viewer 权限只限定该实例操作，不再列为产品功能待办。
- Task 7 的可控资源/存储故障功能验证完成。每请求/ITL 空间成本及完整预算、真实 24h 对照和全流程资源/趋势验收仍待完成；不新增最终批准范围以外的宿主 ENOSPC、专用计数或全部组合测试门槛。

## 完成定义

- M1/M2 的代码、文档、契约与行为测试同步，原指标和失败证据保留。
- 原生前端保持简单；全部项目指标都有可验证的 Grafana 查询与面板配置路径，实时/快照/终态/不可用边界明确。任务 1–3、6 共同构成 M1。
- 一天曲线包含完整所选统计，实时 HM 与已有 HM 公式一致。
- 已完成 Task 不按历史次数累积，实时统计不重复扫描不相关全历史，收尾不全量物化 occupancy。
- 当前工作区无关改动未被覆盖；没有未经授权的 commit/push。
- M4 的性能结论只在目标环境固定条件实测后填写。
