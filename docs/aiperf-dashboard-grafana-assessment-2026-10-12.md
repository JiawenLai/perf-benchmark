# AIPerf Dashboard 与 Grafana：本项目的可行性和职责取舍

日期：2026-10-12。范围：用户给出的 `ai-dynamo/aiperf/src/aiperf/plot/dashboard`、同仓库实时 Web UI，以及本项目现有结果与观测边界。本文是源码与官方文档研究，没有引入依赖、改动生产实现或执行新一轮界面性能测试。

## 结论

**可以实现类似 AIPerf 的交互式 Dashboard；当前不建议把它的 `plot/dashboard` 整套搬进来替换 Grafana。** 对现在已经实现的单 Run 实时观测、GPU/服务监控、Trace 与 profiling 关联，继续使用 Grafana。若产品要强化 Run/Trial 导航、精确请求分页、失败请求下钻、跨 Run 对比和离线结果浏览，工具自己的 Web 界面更适合作为产品入口；复用现有 aiohttp 查询服务和 ResultReader，Grafana承担诊断探索。这是一种长期职责分工，前端选择不改变事实与归档体系。

要区分三件事：Dash 框架能做实时界面；用户链接对应的 AIPerf Dash 实现主要做已有结果的交互分析；完整替代 Grafana 的指标、Trace、日志与 profile 探索，需要额外建设许多能力。Dash 官方提供定时更新与现代 WebSocket callbacks，但这不代表给出的 AIPerf 目录已经实现这些实时路径。[Dash 实时更新](https://dash.plotly.com/live-updates)、[Dash WebSocket callbacks](https://dash.plotly.com/websocket-callbacks)。

## 1. 固定研究版本，区分 AIPerf 的三个界面

AIPerf 当前 main 已下载到临时目录进行源码阅读，固定版本为 [`bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981`](https://github.com/ai-dynamo/aiperf/tree/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981)。这里说的功能以该版本为准，不能由一个目录推断 AIPerf 整个产品的能力。

| 路径 | 技术与数据入口 | 适合参考的目标 |
|---|---|---|
| `src/aiperf/plot/dashboard` | Plotly Dash，启动前读取已有 profiling 结果；单 Run 和多 Run 交互分析 | 指标选择、图表编辑、比较、导出 |
| `src/aiperf/api/static-v2` | Preact + htm + signals；REST 初始快照和 WebSocket 更新 | 当前 benchmark 的实时 Web 页面 |
| `src/aiperf/operator/ui` | Preact SPA，接 Results API、job/sweep、历史结果；实时 KPI 另接 WebSocket | 任务列表、运行工作台、比较与历史分析 |

依据：[Dash Server](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/plot/dashboard/server.py#L14-L83)、[PlotController 启动路径](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/plot/plot_controller.py#L204-L246)、[实时 API 页面](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/api/static-v2/app.js#L4-L121)、[Operator UI 官方说明](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/docs/kubernetes/dashboard-ui.md)。

Operator UI 源码还显式显示 `EXPERIMENTAL / Operator UI preview`；可参考其职责分离和交互设计，不能据此声明其已经经过我们的百万请求验收。[标识与路由](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/operator/ui/app.js#L45-L111)。

## 2. 给出的 Dash 实际能做什么

它提供单 Run 请求时序图、时间切片统计、GPU 利用率与 throughput 关联图、多 Run latency/throughput 与 Pareto 图；支持主题切换、指标选择、图表配置和导出。这些是交互式分析能力，值得学习。其官方调用方式是 `aiperf plot <path> --dashboard`，数据入口是 profiling 结果目录。[AIPerf Plot 官方教程](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/docs/tutorials/plot.md)。

服务启动时先确定结果目录与 single/multi-run 模式，再建立 `RunData` 列表，随后构建 layout、注册 callbacks 和启动 Dash。single-run 会加载逐请求数据；multi-run 初始主要加载汇总，进入某个 Run 时再加载并缓存该 Run 的请求数据。这是按 Run 延后读取，不是数据库请求分页。[启动加载](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/plot/plot_controller.py#L204-L246)、[下钻加载及缓存](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/plot/dashboard/callbacks.py#L5564-L5601)。

GPU 数据由 `gpu_telemetry` JSONL 进入 pandas，服务端指标由其导出的 Parquet 时间序列与 JSON 汇总进入 `RunData`。支持展示这些数据，不等于这个 Dash 目录本身提供 Prometheus 查询、抓取、保留期管理或 Tempo 查询。该目录的 callbacks/builder/cache 在本次检查中未建立 Trace ID、Tempo/TraceQL、span waterfall 等路径。[RunData 数据模型](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/plot/core/data_loader.py#L99-L138)、[GPU/服务指标读取](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/plot/core/data_loader.py#L339-L435)。这是限定目录的结论，不是对 AIPerf 其他子系统的否定。

源码中的 `dcc.Interval` 用于 toast 自动消失，不能当作实时数据刷新证据。[Interval 用途](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/plot/dashboard/builder.py#L725-L734)。

## 3. 不能照搬的数据模型与性能模式

### 请求全量物化

`_read_jsonl_with_error_handling` 遍历文件，将解析后的每条记录追加到 Python `records` 列表；`_load_jsonl` 再构造 `pd.DataFrame(records)`。单 Run 的请求分析由完整 DataFrame 驱动。这与我们的按数据库索引获取一页、精确 total 与 count/page 同快照契约不同。[列表累积](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/plot/core/data_loader.py#L816-L876)、[DataFrame 构造](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/plot/core/data_loader.py#L903-L929)。

**推断**：直接沿用此模型会引入随请求数增长的 Python 解析、内存和图形序列化工作；它没有证明我们需要的百万请求首/中/尾页性能。这不是一次测得的 AIPerf 性能结论，也不是 Dash 框架必然慢。我们应将图表点数、请求分页与正式指标计算留在现有数据层约束下，浏览器只消费所需结果。

### Cache 不能替代有界查询

PlotCache 缓存 `go.Figure`，按 theme 进行 LRU，每个 theme 默认最多 50 个；key 包含 plot/config/run selection/theme。它限制图数量，没有定义图形字节预算或数据提交版本，因此不能直接用作持续写入结果的实时一致性缓存。下钻还缓存完整 `RunData`。[Figure Cache](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/plot/dashboard/cache.py#L21-L172)、[下钻缓存](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/plot/dashboard/callbacks.py#L5587-L5600)。

相反，实时 Operator KPI 的 WebSocket 客户端有每条时序最多 120 点、最大保留年龄 5 分钟的约束，值得参考其“有界视图”的思路；这些是临时展示点，不可替代正式汇总或我们的永久时间桶。[实时点上限](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/operator/ui/lib/job-ws.js#L4-L87)。

### 强耦合和公式差异

Server/Builder/Callbacks 依赖 AIPerf 的 `RunData`、metric models、plot configuration、GPU aliases、数据准备与图表生成器。该 dashboard 目录在固定版本合计 11,470 物理行，尚未计入外围 loader/generator/model 代码；它不是一个只有页面组件的独立库。[数据加载依赖](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/plot/core/data_loader.py#L11-L48)、[Callback 依赖](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/plot/dashboard/callbacks.py#L20-L82)。

其中还存在衍生 throughput 的可视化方法和 per-request chunk 统计计算，不能直接当作我们的正式公式。在本项目中，TTFT/ITL/TPOT/E2E、成功/失败/重试、unavailable、测量窗口与比较统计继续由 Metrics 和 ResultReader 定义；前端只画已定义的结果。[AIPerf dispersed throughput 说明](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/docs/tutorials/plot.md)、[chunk 统计计算](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/src/aiperf/plot/core/data_loader.py#L931-L960)。

依赖声明包括 Dash 3.1、dash-bootstrap-components 2.0、Plotly 6.4 和 pandas 2.3；本项目现有入口使用 aiohttp，没有这套 Dash/Flask 依赖。AIPerf 使用 Apache-2.0，若实际复制源码需遵循 LICENSE、ATTRIBUTIONS 和源文件通知要求；参考 UI 设计和使用独立维护的图表库不等于整库移植。[AIPerf 依赖](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/pyproject.toml#L14-L50)、[LICENSE](https://github.com/ai-dynamo/aiperf/blob/bfa5ab1d4bb5cd1292862d44e4f3a5441cf00981/LICENSE)、[本项目依赖](../pyproject.toml)。

## 4. 与本项目现状对照

本项目已经有 Grafana Run 列表和单 Run 页面；单页按 benchmark、serving、GPU/互联、Nsight、压测客户端五个来源分区，默认 5 秒刷新。正式结果来自活动 SQLite 与永久 Parquet 汇总，查询服务独立于 Observer。[Run 观测说明](run-observation.md)。

| 需求 | AIPerf 给出的 Dash 实现 | 继续 Grafana | 工具自己的 Web 入口 |
|---|---|---|---|
| 当前 Run 状态、正式指标、趋势 | 已有结果分析；需要改接实时 ResultReader | 现有看板已覆盖 | 复用相同 API，可以统一产品导航 |
| Run/Trial/请求筛选与精确分页 | 逐 Run 加载请求 DataFrame，需替换数据层 | 已接请求/Attempt Query 分页 | 更容易控制筛选、分页状态及下钻交互 |
| 跨 Run 正式结果对比 | 强项，但采用 AIPerf 模型与公式 | 可继续消费已有正式汇总 | 遵循 comparison_points 与正式比较契约建设工作台 |
| GPU、服务端指标与监控历史 | 能画导出的 GPU/服务指标；不能由此推断在线查询能力 | 已有 Prometheus 数据源和看板 | 要复用 Prometheus查询，增加相应适配与展示 |
| Trace 搜索、span 时间线、日志与 profile 关联 | 指定目录没有相应路径 | Tempo/Explore 等成熟能力 | 可提供关联入口；重建完整探索成本高 |
| 无诊断平台时浏览正式结果 | Dash 可以作为本地独立分析服务，但数据模型须改 | 运行 Grafana/插件/查询服务才能用对应看板 | 适合轻量、本地与归档结果浏览 |

Grafana 的 Prometheus 数据源提供现成的指标查询入口；Tempo 数据源提供 TraceQL、Trace 检索、时间线及 logs/metrics/profiles 关联。[Prometheus 官方文档](https://grafana.com/docs/grafana/latest/datasources/prometheus/)、[Tempo 官方文档](https://grafana.com/docs/grafana/latest/datasources/tempo/)。在线官方 latest 文档会更新；本项目固定 Grafana 11.6.11，不能因 latest 展示新功能便承诺当前部署已具备全部新版本能力。[本项目固定版本](run-observation.md)。

把 Grafana 页换成 Dash/自有前端，只减少或替换展示层；**不会自然消除 Prometheus、Tempo、Loki、Pyroscope 和 Alloy 的数据职责**。如要连这些一起删除，就需要另行实现采集、查询、历史保留和诊断探索。也不能用原始 `/metrics` 快照直接等价替代 counter rates/resets、histogram 与带 labels 的时间范围查询。

## 5. 推荐的长期分工与最小闭环

现阶段继续 Grafana，先避免为界面变化重建已经可用的诊断平台。若下一项明确产品需求是更好的结果工作台，则实现以下闭环：

1. 现有 aiohttp results 服务同时提供静态 UI；Run 列表 → 单 Run/Trial → 正式指标及桶曲线 → 分页请求 → 全部 Attempt → 诊断关联入口。
2. 所有正式结果仍通过 ResultReader。沿用默认 50 条请求分页、最大 1,000 条单页、精确 total/count-page 同快照、线程查询与 4 active + 32 waiting 准入；图表使用已持久化桶和既定 10,000 点上限，不在前端重算正式分位数。
3. 当前 5 秒级刷新可以继续轮询已有 API；不把 WebSocket 当作功能成立的前置要求。采用实时通道也只能通知/展示，不能建立另一套事实来源。
4. 产品页面提供 Run、所选时间范围、Trace ID 和 diagnostic association 的导航；深入 span、日志、profile 或 Nsight 时进入 Grafana/相应成熟工具。不能把服务采样关联冒充逐请求 GPU 因果证明。
5. 独立封存和清理不随 UI 改变：summary 永久；SQLite 和 Parquet details 共用 Run 结束后七天期限；诊断后端独立保留。详情到期展示 `detail_expired`，Trace 缺失展示覆盖不足。七天后未永久保存的任意请求 CDF、任意窗口重新聚合不能靠新 UI 补回。

这些约束来自现有 [结果查询与分页](run-observation.md)、[Observer/Trace 边界](observation.md)、[七天明细和永久汇总](tiered-result-storage-design-2026-09-30.md)。用户附件中将 SQLite 限为 metadata、另写正式 `run.json/summary.json/requests.parquet` 的旧描述，应按上述当前事实链更新，不能随 Dashboard 选择重新引入并行正式结果来源。

对于前端实现，Dash 是 Python 团队维护交互分析界面的可行选择；若重心是产品导航、精确表格分页和状态保留，现有 HTTP API + 轻量独立 Web 前端更贴近本项目的模块边界。图表可使用成熟 Plotly.js；若选 React，也有官方维护的 react-plotly.js，选择不需要把 AIPerf 的 Python callbacks 一并复制。[Plotly React 集成](https://plotly.com/javascript/react/)。不新增 FastAPI 仅为了模仿另一个项目的入口。

## 6. 后续验收应测什么

若实施新的 Web/Dash 页，应使用此前相同冻结结果集、同一正式公式和原有门槛复测，而不是由框架选择推断性能更好：

- 请求首/中/尾页、失败/取消/重试、稀疏/重复 ordinal 与精确 total；分页结果逐值相等。
- 正式 summary、统计窗口、时间桶与比较结果逐值一致；无观测、诊断缺失、详情过期、summary-only 可正常表达。
- 5 秒刷新下查询延迟、并发准入、CPU/RSS，与客户端发压和尾延迟影响。
- 浏览器实际图形点数、响应字节数、解析/渲染时间、分页交互及长时间运行内存；这些没有被此前数据库/API 基准自动覆盖。
- Trace 与 GPU/服务样本只是诊断证据；没有跨服务 span 或时钟同步实测时，不声称完整因果链已经成立。

本次没有运行 AIPerf Dashboard、没有接入真实 Prometheus/Tempo/GPU，也没有测它的百万请求内存或渲染时间。本文关于 scale 的评价是源码机制推断，已有本项目性能结果属于先前报告，不能当作新前端的实测结果。
