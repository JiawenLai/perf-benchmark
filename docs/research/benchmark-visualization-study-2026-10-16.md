# 性能测试可视化：参考工具、热门 AI 项目与工作台方案（2026-10-16）

本文聚焦此前参考工具的可视化实现，服务于已选方向：**分析工作台（拐点、比较、下钻）+ 实时驾驶舱**。AI 对话作为后续辅助入口，不作为主导航。下文的建议是结合本项目约束作出的设计判断，不是上游已证明的性能结论。

## 证据范围

核验日期为 2026-10-16。检查官方文档及 GitHub API 返回的截止该日最新可访问默认分支提交；这些提交代表源码快照，**不等于最新发行版或已部署版本**。没有实际启动上游 Web 服务，因此本文确认的是文档和源码存在相应能力，不声称已经完成运行时交互、浏览器或性能验收。

| 工具 | 检查的源码 SHA | 提交时间（UTC） |
| --- | --- | --- |
| GuideLLM | `88ba018c3b749684a860aa9e626ef661f503c538` | 2026-10-15 21:58:07 |
| AIPerf | `1dfaea5fef059d32b7198b3da5325ae415be80c9` | 2026-10-15 20:11:51 |
| EvalScope | `fc9955efbc190029c92cb30effd36f3c895deb8b` | 2026-10-15 09:53:32 |
| k6 | `3afb7be136269c18cface16e2751b9fddd42b90a` | 2026-10-15 12:21:40 |
| Locust | `bfc8a2a8eb2ea0ac0e74819389b447b30c839f76` | 2026-10-15 20:08:25 |

当前仓库的参考清单见 [README](../../README.md#参考项目与致谢)，既有对比见 [六维对标报告](benchmark-six-dimension-gap-plan-2026-10-13.md)。本次重新查验在线源码，不能沿用“GuideLLM 只有终端”或“EvalScope 只有 Gradio”的旧印象。

## GuideLLM：可离线分享的分层报告

**已存在。** 输出支持自包含 HTML，CSS/JavaScript 内嵌；另有静态图表输出。HTML 顶部有 RPS、输出/总 token throughput、P95/P99 请求延迟与 TTFT/ITL、错误率。主体分为 Summary、Performance、By turn、Details。Run 选择器更新顶部指标与延迟分解，跨 Run 图仍保留比较上下文；各指标旁提供口径帮助入口。[官方输出说明](https://github.com/vllm-project/guidellm/blob/88ba018c3b749684a860aa9e626ef661f503c538/docs/en/guides/outputs.md)、[HTML 模板](https://github.com/vllm-project/guidellm/blob/88ba018c3b749684a860aa9e626ef661f503c538/src/guidellm/benchmark/outputs/html_report/template.html)

**适合借鉴。** 我们的完成页可以先回答“这次跑得怎样”，再分“容量与延迟 / 多轮 / 请求详情”；将“当前选中的 Trial”显式显示在 KPI 上，避免把某一个 Trial 的数字当成整个 Run 的结论。单文件报告适合发给同事复核。

**局限。** 静态报告服务于完成后的阅读；不能据此推断它已经提供统一实时运行管理台。模板里的“延迟分解”也不能直接复制为本项目公式：P95 的多个阶段通常不具备可直接相加的语义，必须由自身测量契约决定展示。

## AIPerf：最值得借鉴的容量分析图与实验比较

**已存在。** `aiperf plot` 区分单次运行与多运行模式。多运行图含 TTFT–throughput、每 GPU token throughput–latency/interactivity 的 Pareto 图及联合不确定性图；单运行默认含 TTFT 时间序列、逐请求 TTFT timeline、时间切片 TTFT/ITL，以及有遥测时的 GPU utilization 与 throughput。Dash 模式可切换 avg/P50/P90/P95/P99、勾选 Run、切换对数轴、点数据查看配置、增加自选坐标图、导出 PNG。[固定快照的绘图教程](https://github.com/ai-dynamo/aiperf/blob/1dfaea5fef059d32b7198b3da5325ae415be80c9/docs/tutorials/plot.md)

**适合借鉴。** 分析工作台的主图应优先采用“吞吐–延迟”而非堆满仪表盘：颜色表示版本，点表示 Trial，标注并发或请求速率；加入用户给定的 SLO 阈值区，点选后打开该 Trial 的配置、失败率与请求下钻。Baseline 与候选版本保持稳定颜色。实时页使用同步时间轴观察负载、throughput、TTFT/P99、错误率，有 GPU 数据时再增加资源曲线。

**局限。** 文档明确指出绘图依赖规定的 export 文件名；GPU 图需要相应遥测，缺数据时不能空图伪装为 0。这里的 dashboard 是对 profiling artifacts 的交互探索，不能把“实时切换统计量”误写成压测进行中的实时数据流。其 dispersed-throughput 图将一个请求的 output tokens 均摊至生成区间，是可视化模型，不能直接宣称为逐 token 实测吞吐。本项目应保留自己的 token、ITL 和时间窗口口径，不照抄指标名称。[同一教程中的数据条件与公式](https://github.com/ai-dynamo/aiperf/blob/1dfaea5fef059d32b7198b3da5325ae415be80c9/docs/tutorials/plot.md#dispersed-throughput)

可直接查看官方图例：[TTFT 与 throughput](https://github.com/ai-dynamo/aiperf/blob/1dfaea5fef059d32b7198b3da5325ae415be80c9/docs/diagrams/plot-examples/multi-run/ttft-vs-throughput.png)、[GPU 与 throughput 时间线](https://github.com/ai-dynamo/aiperf/blob/1dfaea5fef059d32b7198b3da5325ae415be80c9/docs/diagrams/plot-examples/single-run/time-series/gpu-utilization-and-throughput-over-time.png)。

## EvalScope：从结果库到请求证据的完整导航

**已存在。** 当前源码有 React Web 前端与 service，而不只是早期界面。可扫描 outputs、筛选报告、提交任务并看进度/日志。性能详情分 overview/charts/runs；多运行 sweep 图包括 latency、TTFT、TPOT、RPS、tokens/sec、success rate。Runs 页提供运行选择器、分位数、逐请求表和 Plotly 图，并可按成功/失败筛选、分页。源码对只有一个运行的报告主动隐藏无意义的 sweep 趋势页；Embedding/Rerank 视图不显示 TTFT/TPOT。[可视化文档与截图](https://github.com/modelscope/evalscope/blob/fc9955efbc190029c92cb30effd36f3c895deb8b/docs/en/get_started/visualization.md)、[性能详情](https://github.com/modelscope/evalscope/blob/fc9955efbc190029c92cb30effd36f3c895deb8b/evalscope/web/src/pages/PerfReportDetailPage.tsx)、[逐请求下钻](https://github.com/modelscope/evalscope/blob/fc9955efbc190029c92cb30effd36f3c895deb8b/evalscope/web/src/components/perf/PerfRunsTab.tsx)、[图表分组](https://github.com/modelscope/evalscope/blob/fc9955efbc190029c92cb30effd36f3c895deb8b/evalscope/web/src/domain/perf/charts.ts)

**适合借鉴。** 用户路径应连续：结果列表 → 选两个 Run 比较 → 点某个 Trial → 点异常时间段 → 看请求/Attempt 证据与外部 Trace。每一步保留筛选上下文。单次测试默认进入分布/请求页；有多个比较点才显示容量曲线，避免漂亮但空洞的图。

**局限。** 质量评测页的雷达图、总体能力分数、样本全文浏览，不能直接挪来做 serving 性能判定。本项目不应将不同单位指标归一化后拼成“综合性能分”；也不能为了复用预测浏览器，把请求/响应正文写进正式结果。EvalScope 的模型质量比较与性能比较是不同路径，不能把质量页的 2–3 模型限制套给性能比较。

## k6：实时到离线报告的一致体验

**已存在。** 开源 k6 的内置 Web Dashboard 可观察测试中的实时结果，并导出可分享的自包含 HTML。文档给出默认 10 秒更新周期；报告只有在测试时长大于三倍聚合周期时才包含图表。Grafana 集成则进一步把测试数据与应用、系统指标放到同一仪表盘，支持跨测试比较；这涉及额外数据源/后端，需与内置本地 Dashboard 区分。[Web Dashboard 文档](https://grafana.com/docs/k6/latest/results-output/web-dashboard/)、[Grafana 集成文档](https://grafana.com/docs/k6/latest/results-output/grafana-dashboards/)

**适合借鉴。** 实时驾驶舱与完成后的报告复用图表结构，让用户不用重新学习；显示明确的“更新时间、统计窗口、当前运行状态”。外部 GPU/服务指标可以按共同时间范围对齐，作为诊断证据，不混入正式客户端测量。

**局限。** 通用 HTTP dashboard 不自动具有 LLM 的 token、TTFT、流式输出事件语义。k6 官方说明浏览器保持连接可能影响进程退出，提示我们展示端的连接生命周期不能阻碍 Run 完成与资源释放。上述是架构启示，不是对本项目已经发生该问题的判断。

## Locust：实时状态和少量图表就能看出饱和

**已存在。** Web UI 的 Statistics/Charts/Failures/Exceptions/Workers/Download Data 等入口分工明确。Charts 主要显示总 RPS 与 failures/s、响应时间分位数、运行用户数。官方教程用同一时间轴解释：用户数继续上升，RPS 停滞而响应时间急升，就是服务接近饱和的典型观察模式。[官方教程](https://docs.locust.io/en/stable/quickstart.html)、[固定快照的导航](https://github.com/locustio/locust/blob/bfc8a2a8eb2ea0ac0e74819389b447b30c839f76/locust/webui/src/components/Tabs/Tabs.constants.tsx)、[实时曲线](https://github.com/locustio/locust/blob/bfc8a2a8eb2ea0ac0e74819389b447b30c839f76/locust/webui/src/components/SwarmCharts/SwarmCharts.tsx)

**适合借鉴。** 实时页保持三组主曲线：实际 offered/admitted/completed 负载与并发、延迟、失败；让颜色和时间轴一致。顶部始终可见运行状态与进度，错误表独立提供按类型聚合与实例下钻，降低被大量日志淹没的概率。

**局限。** Locust 的用户数不等于我们模型中的请求并发，通用 response time 不等于 TTFT。上述曲线模式可以提示饱和，但不能独立证明服务端瓶颈位置，更不能取代重复测试、客户端有效发压检查和 SLO 资格判断。

## 对本项目的优先采用顺序

1. **分析工作台**：借鉴 AIPerf 的吞吐–延迟比较 + EvalScope 的结果库和逐层下钻；主图直接回答“更快了没有、最大可用负载在哪、哪个群体拖慢”。
2. **实时驾驶舱**：借鉴 Locust 的三组同步曲线 + k6 的实时/完成页一致结构；明确当前窗口与累计结果，保留失败、取消、pending 的真实边界。
3. **可分享报告**：借鉴 GuideLLM 的分层、自包含和口径帮助；所有数字来自 ResultReader，同一视图能够回到 Trial、请求与 Attempt。
4. **后续智能辅助**：可生成“值得检查的时间段/比较差异”入口与带证据的解释；容量判定、分母、公式、异常筛选首先使用确定性计算，AI 不改写事实，也不直接替代正式指标计算。

这几项的价值来自图表与证据联动、运行上下文连续和信息层级。增加更多图表、3D 装饰或把聊天框做成首页，都不是当前已选方向的必要条件。

## 当前项目：底座已经有，主要缺口在信息组织与联动

本节根据本轮 CodeGraph 和源码审查整理，**没有重新启动真实压测或验证现有产品的浏览器行为**。代码存在不等于部署环境已经可用。当前保留统一工作台入口和内嵌 Grafana 的设计；本次不建议另建一套平行展示入口。

| 范围 | 已有能力 | 优化空间与源码证据 |
| --- | --- | --- |
| Run 总览 | 结果列表、状态、指标卡、Trial 与统计窗口选择 | 先回答“是否有效、压力是否打到、尾延迟是否达标”，再展开细节。[Run.tsx](../../frontend/src/pages/Run.tsx) |
| 趋势 | Plotly 图、10 秒桶、最多 6 项指标、框选同步时间范围 | 已能框选；缺的是框选后各图、请求表与诊断的完整连续路径。当前框选不会重算正式统计。[Run.tsx](../../frontend/src/pages/Run.tsx)、[Plot.tsx](../../frontend/src/Plot.tsx) |
| 请求与诊断 | Turn/Attempt 分页、状态/身份/时间筛选、内嵌 Grafana、Trace 与资源诊断 | 让用户保持筛选和返回位置，明确诊断覆盖率及缺失原因。[Requests.tsx](../../frontend/src/pages/Requests.tsx)、[诊断说明](../run-observation.md) |
| 实验比较 | 两组 Run/Trial、最多 4 个指标规则、条件可比性和退化判定、同单位分组柱图 | 当前需要手填身份和规则，使用门槛偏高。改成实验搜索选择器、条件差异表及差值图。[Compare.tsx](../../frontend/src/pages/Compare.tsx) |
| 高级统计 | 已提供统计、分组和证据数据 | `Run.tsx` 的完整 statistics、evidence、groups 仍直接展示 JSON；阶段信息已有表格。优先把现成数据做成可读表和图，不能笼统说“都没有”。 |
| 离线报告 | 正式摘要、容量文字和表格、分组条形图 | 趋势目前主要为表格，可升级为与工作台语义一致的趋势图和分享视图。[报告模板](../../perf_benchmark/plugins/exporter/html/report.html) |

现有前端已经使用 React、TanStack Query、React Router、Plotly/react-plotly，详见 [package.json](../../frontend/package.json)。容量点图、差值图、同步时间序列和阶段耗时图可以先复用当前依赖；没有必要为了外观更换框架。当前使用 Plotly basic bundle，若要热力图等高级 trace，必须先核实 bundle 能力。仅有分位数时，不能伪造直方图、CDF 或箱线图；应先确认可靠的分布汇总是否存在。

## GitHub 高关注 AI 可视化与分析项目

查询时间为 **2026-10-16 10:19–10:22，Asia/Shanghai**。以下 stars 为官方 API 的查询快照，`pushed_at` 使用 API 的 UTC 时间。总 stars 反映累计关注，push 反映仓库活动，**两者均不能证明最近一周/月涨幅或 Trending 排名**。本轮 GitHub Trending 周/月页面连接超时，因此只采用“高关注、近期有活动”的表述，不声称它们是近期增长榜单。

| 项目 | Stars 快照 | pushed_at（UTC） | 对本项目的参考价值 |
| --- | ---: | --- | --- |
| [Data Formulator](https://github.com/microsoft/data-formulator) | 17,566 | 2026-10-13 23:44:00 | AI 数据分析、可编辑图表、分析分支与报告 |
| [marimo](https://github.com/marimo-team/marimo) | 23,198 | 2026-10-15 23:31:55 | 图表/表格选择联动、可复现交互分析 |
| [json-render](https://github.com/vercel-labs/json-render) | 18,681 | 2026-10-13 20:00:54 | 从受控组件目录生成结构化视图 |
| [WrenAI](https://github.com/Canner/WrenAI) | 17,875 | 2026-10-15 02:17:56 | 给 AI 固定指标语义、来源与验证规则 |
| [Streamlit](https://github.com/streamlit/streamlit) | 46,004 | 2026-10-15 23:07:26 | 成熟的图表选择与局部刷新模式；不是新兴 AI 可视化专用项目 |
| [CopilotKit](https://github.com/CopilotKit/CopilotKit) / [AG-UI](https://github.com/ag-ui-protocol/ag-ui) | 38,044 / 16,607 | 2026-10-16 02:19:21 / 2026-10-15 22:14:20 | 后续 Agent 与页面状态同步；不是图表库 |

热度与活动数据来自官方 API：[Data Formulator](https://api.github.com/repos/microsoft/data-formulator)、[marimo](https://api.github.com/repos/marimo-team/marimo)、[json-render](https://api.github.com/repos/vercel-labs/json-render)、[WrenAI](https://api.github.com/repos/Canner/WrenAI)、[Streamlit](https://api.github.com/repos/streamlit/streamlit)、[CopilotKit](https://api.github.com/repos/CopilotKit/CopilotKit)、[AG-UI](https://api.github.com/repos/ag-ui-protocol/ag-ui)。API 是可变来源；此表保留的是查询时快照。

### Data Formulator：把分析过程变成可以回看的分支

官方工作区将自然语言、解释、表格和可编辑图表结合；Data Threads 允许从旧步骤分支，比较探索路径，最终组织成报告。[官方 README](https://github.com/microsoft/data-formulator/blob/main/README.md)

我们可以借鉴的效果是：“总体延迟” → “长输入请求” → 分支为“成功请求”和“失败请求”；每一步保留 Run、Trial、筛选与统计口径。用户能够返回前一步，并把确认后的视图放进报告。这里保存的是分析视图和引用，不复制一套结果事实。

它面向任意数据分析与转换；本项目不能照搬为“让 AI 随意转换结果表后定义新指标”。正式数值与指标定义继续由 Metrics/ResultReader 管理。

### marimo：框选一批点，整个分析跟着它变化

官方文档展示图表选择、数据表选择返回原 dataframe 子集，并自动更新依赖该状态的分析单元。[DataFrames](https://docs.marimo.io/guides/working_with_data/dataframes/)、[交互机制](https://docs.marimo.io/guides/interactivity/)

最贴合我们的效果：在输入长度与 E2E 图中选中长尾请求，请求列表和分组视图同步切换到同一群体；显示“当前筛选 126 / 10,000”，再与全量或另一 Run 的同条件群体比较。126/10,000 仅为交互示例，不是本项目实测数据。无需把 notebook 和任意代码执行暴露给普通压测用户，借鉴选择联动即可。

### json-render：AI 选受控的视图，应用负责数据和行为

开发者定义有类型的组件、参数和动作 catalog；AI 生成结构规格，由应用自己的组件 registry 渲染，并支持数据绑定。[官方文档](https://json-render.dev/docs)、[数据绑定](https://json-render.dev/docs/data-binding)

对本项目可以限定为“容量图、时间趋势、差值表、分组图、请求明细”等成熟视图。AI 可以把“看看大输入是不是拖慢了”映射为已有维度与视图；应用检查字段、单位、数据可用性和查询范围后执行。schema 合法只说明结构被允许，不代表选图正确、数值正确或结论正确。

仓库还存在 [Jev 组合 UI 的实验](https://github.com/vercel-labs/json-render/blob/main/apps/web/lib/jev/README.md)，通过有限判断由代码组装组件树。文档明确它是实验，结构校验不能保证 UI 选择正确，根节点/分组/规划有已知弱点，置信度没有校准为统一质量门槛。可以参考模式，不能据此认定其已适合直接承担本项目的生产分析。

### WrenAI：先约束指标含义，再开放自然语言分析

当前主线已经转向治理语义层、Agent CLI/MCP 与查询验证；旧聊天 BI 在 `legacy/v1`，当前开源核心与商业 UI 应区分。[当前 README](https://github.com/Canner/WrenAI/blob/main/README.md)、[架构说明](https://docs.getwren.ai/oss/reference/architecture)

借鉴点是向 AI 提供指标目录：名称、单位、窗口、分母、可用性、非流式限制和证据身份；先映射到可用对象，再查询与解释。本项目已有结果模型，不需要引入通用 Text-to-SQL 平台或另建公式系统。

### Streamlit、CopilotKit 与 AG-UI：借交互模式，按需求再决定依赖

Streamlit 支持 Plotly 点选/框选等事件；fragment 可独立刷新及定时重跑。[图表选择](https://docs.streamlit.io/develop/api-reference/charts/st.plotly_chart)、[局部刷新](https://docs.streamlit.io/develop/concepts/architecture/fragments)

驾驶舱可以借鉴“刷新局部数据，但保留用户缩放、时间选区、请求选择与滚动位置”。这不要求切换现有 React 框架。

CopilotKit 的生成 UI/共享状态与 AG-UI 的状态快照/增量协议，适合后续让 AI 感知当前 Run、时间和筛选，再更新同一页面的视图。[CopilotKit](https://github.com/CopilotKit/CopilotKit/blob/main/README.md)、[AG-UI 状态机制](https://docs.ag-ui.com/concepts/state)。它们不直接解决当前容量边界和请求联动，暂不作为第一阶段依赖。

**排除旧印象：**[Vanna 官方 API](https://api.github.com/repos/vanna-ai/vanna) 本次返回 `archived=true`，23,816 stars，最后 push 为 2026-02-02 14:14:20 UTC；不列为正在活跃的推荐候选。API 未给出归档发生时间，不推测归档日期。

## 建议的产品效果：一个入口，两种工作状态

### 实时驾驶舱：先判断这次测试是否值得继续

第一屏围绕三个问题组织：压力是否按计划打到、延迟/错误何时变坏、可用证据是否足够。

- 顶部显示运行状态、最后数据时间、选定统计窗口，以及目标速率/实际 offered/admitted/completed、活动请求、尾延迟和错误。每项仅在实际可获得时显示；进度与负载事实通过现有公共查询提供，不从 scheduler/runtime 私有状态抓取。
- 主体用共享时间轴的速率、延迟、错误三组曲线，显示每项单位。GPU/服务遥测按需展开，并显示采样周期与覆盖，避免将不同来源拼成同等精度的事实。
- 用户框选异常区间，趋势、请求筛选和已有 Grafana 诊断同步到同一时间范围。固定“跟随最新 / 暂停跟随”，后台刷新不重置历史选区。
- 分开显示累计正式统计、趋势桶统计与当前筛选。不能把“过去 10 秒 p95”写成整次 Run 的 p95，不能把局部筛选伪装成正式统计重算。

“完成速率停滞、活动请求和延迟上升”只能标注为值得检查的观察模式；没有客户端/服务端证据时不写“GPU 饱和”“网络瓶颈”等原因。

### 分析工作台：让一次比较自然走到证据

1. 从实验库选基线与候选 Run，先展示模型、版本、设备、输入/输出长度、协议、流式方式和允许变化条件；不可比时明确说明原因。
2. 有多个合格负载点时显示容量探索：横轴目标负载，纵轴完成吞吐与延迟分别作图，避免双轴混淆；SLO 线与达标/失败/证据不足状态同时可见。
3. 点一个 Trial，直接看同条件指标差异、长尾分组及异常时间段，再进入请求和 Attempt。
4. 选择慢请求后沿用身份和时间进入现有 Trace；没有诊断数据时展示未采集、未命中采样、后端不可用或过期，不能显示为零。
5. 将一组筛选和图表保存为分析视图，随后可回看、分支、加入分享报告。报告继续从 ResultReader 派生。

容量页只标记“最高已观测达标测试点”与“已观测失败点”；测试点之间、测试范围之外、复测冲突区域保持未知。连接线仅辅助阅读，不作插值承诺。延迟 SLO 达标还不等于测试完整有效，仍需独立核对负载资格、失败、取消、样本量与重复实验。

## TypeSafe：智能判断适合替换哪些脆弱逻辑

本轮按已调用技能阅读了 [实时文档索引](https://docs.typesafe.ai/llms.txt)、[Choice](https://docs.typesafe.ai/primitives/choice.md)、[function calling](https://docs.typesafe.ai/cookbooks/function_calling.md) 和 [citation check](https://docs.typesafe.ai/cookbooks/citation_check.md)。没有安装 SDK、调用模型或验证识别准确率。

适合应用层的三个窄判断：

| 用户目标 | 判断输入与输出 | 替代的脆弱写法 | 确定性边界 |
| --- | --- | --- | --- |
| “这次哪里慢” | 用户问题 + 可用指标/视图候选 → Choice 选择视图与维度；保留无匹配 | 越来越多的中文关键词、正则和嵌套意图分支 | 查询参数必须来自候选集并校验；数据缺失时明确展示 |
| “和上次比一比” | 当前 Run + 检索到的候选 Run → 选择可能意指的基线；不确定时让用户选择 | 从名称或自然语言时间中硬解析一个 Run | 条件可比性、正式差异与退化阈值沿用现有代码 |
| “这段结论有证据吗” | 结论 + 对应数据引用 → 判断是否有支持/矛盾/不足 | 通过词语命中推断解释是否可信 | 模型判断不构成事实证明；数值一致性、身份和来源由代码校验，原因不足时不发布强归因 |

TypeSafe Choice 返回候选概率和 confidence；confidence 反映答案分布集中程度，不是“结论为真的概率”，也不能固定用一个未经目标数据评估的阈值自动发布结论。独立判断可以批量请求；性能、成本和误判后果必须用项目问题样本测量。自由文本说明还需要适合生成文本的模型或模板，不能声称 Jev 自身输出完整推理报告。

不建议替换的部分：协议/SSE 解析、配置 schema、请求身份、计时、token usage、聚合、分母、资格判定、数据库查询边界。它们需要精确契约与可复算结果，AI 的语义判断不能替代这些规则。第一阶段的驾驶舱和工作台可以完全独立于模型服务运行；智能建议作为后续可选能力，不增加运行热路径依赖。

## 分阶段落地与验收

| 阶段 | 最小完整交付 | 验收重点 |
| --- | --- | --- |
| 1：让现有数据可读 | 高级统计/分组 JSON 改为任务表图；实验选择器；容量测试点 + SLO + 条件差异 | 数字逐项对应 ResultReader；单位/窗口/分母/availability 正确；未知区间不被填补 |
| 2：打通实时排查 | 同步时间轴、跟随/暂停、框选→请求→Attempt→现有诊断；显示更新时间与覆盖 | 刷新不丢选区；后台页停止无用查询；读请求有界；异常和过期空态准确 |
| 3：可重复的分析 | 保存视图、分析分支、同条件比较与可分享报告 | 重开视图能恢复查询条件；正式数据只引用同源结果；7 天后能识别明细不可用 |
| 4：智能辅助 | 在已有视图目录内理解问题、推荐分析路径、解释有证据的差异 | 标注问题集评估；无匹配/歧义/缺数据可处理；AI 不改变任何正式数值和门槛 |

先以当前趋势粒度跑通完整链路，不为“实时”另加逐 chunk 事件队列。刷新频率、点数上限和分页大小需要根据 UI 响应与 reader 开销测量确定；不在设计讨论中承诺尚未测量的刷新周期。

性能验收需要同负载比较：界面关闭、打开未交互、持续刷新、框选下钻四种状态。关注客户端 CPU/内存/事件循环调度、reader 查询延迟及压测尾延迟，保持已有测量门槛；请求测量与落库可靠路径不因展示改变。真实服务与数据集不可用时，只能验收交互与查询正确性，不能声称已证明压测无干扰。

关键语义继续遵循 [请求分析](../request-analysis.md)、[Observation](../observation.md)、[结果保留与读取](../tiered-result-storage-design-2026-09-30.md)：Metrics → Saver → SQLite/封存 → ResultReader 是正式事实来源；详情和诊断遵守保留期；共享 GPU、跨时钟和采样 Trace 保持诊断身份。不能用少量分位数重建分布，也不能把不同桶/阶段的 p95 简单平均或相加。

## 本轮交付与未验证边界

本轮交付为研究报告和用于讨论的双视图交互示意，没有修改产品实现、安装前端依赖或 commit/push。示意包含时间选区、示例请求选择、实验负载选择与 SLO 切换，全部使用明确标注的合成数据；它不代表已有生产功能、真实测试结果或性能提升。

示意已用浏览器检查：1024 px 桌面与 320 px 窄屏无页面横向溢出，浅色/深色可读；真实指针拖选 22–36 s 能更新请求列表，选请求能更新计时详情；切换到 600 ms SLO 与 64 req/s 后，图表、已观测达标点和差异表同步更新。报告内 13 个本地链接均存在，`git diff --check` 通过。部分外部 GitHub 页面在额外 HEAD 可达性检查中超时，因此不声称全部外链已通过可达性检查；上游能力结论仍依据研究阶段读取的官方材料。没有运行产品全量测试，本轮不涉及产品实现改动。

上游产品能力依据官方源码/文档，未启动上游应用。GitHub 热度依据一次 API 快照，没有榜单增长证据。产品改造范围和最终视觉风格仍需结合本轮示意讨论；实际实现应按上表先完成最小端到端路径，再扩展。

## 后续实现：借鉴 AIPerf TUI 的结果组织

此节记录用户提供 AIPerf TUI 截图后的新增研究与实现，不改变上述初次研究交付的历史范围。2026-10-16 查询到的上游主线源码快照为 `c622220b91df9c9f7c9c384de6e7a6a56e343dfe`，不是发布版本；没有启动上游 TUI。

- AIPerf 实时矩阵以指标为行，`avg/min/max/p99/p90/p50/std` 为列；指标短名和单位合并显示，数值右对齐，不可用数据明确显示 `N/A`，按指标身份更新行。[实时指标面板源码](https://github.com/ai-dynamo/aiperf/blob/c622220b91df9c9f7c9c384de6e7a6a56e343dfe/src/aiperf/ui/dashboard/realtime_metrics_dashboard.py#L41)
- 最终控制台报告按 `MetricConsoleGroup` 分组，包括 Effective、Active、Usage、Cache、Prediction、Audio、Reasoning 等。分组表达各类数据的用途，不把所有指标堆在同一张长表。[报告分组源码](https://github.com/ai-dynamo/aiperf/blob/c622220b91df9c9f7c9c384de6e7a6a56e343dfe/src/aiperf/exporters/console_metrics_exporter.py#L25)
- 进度、指标、日志有独立区域和焦点，主布局左窄右宽，日志有受限高度。[布局源码](https://github.com/ai-dynamo/aiperf/blob/c622220b91df9c9f7c9c384de6e7a6a56e343dfe/src/aiperf/ui/dashboard/aiperf_textual_app.py#L48)、[官方 UI 说明](https://docs.nvidia.com/aiperf/tutorials/configuration/user-interface)

本项目借鉴其固定矩阵、分组与区域分工，采用适合当前 Web 需求的转置：**指标作为列，统计值作为行**，不是声称 AIPerf 已采用此方向。默认时间表只展示 TTFT、TPOT、ITL、E2E 四列，Mean、P50、P90、P95、P99、Min、Max 七行。其他耗时表折叠；吞吐、Token、并发、请求及缓存分别查看。标量用独立的“数值”行，样本数另列，避免给整体速率伪造分布。

当时的结果工作区分为“指标统计 / 趋势分析 / 测试信息”。轮次和正式统计窗口放在表旁；时间区间只在趋势分析中操作。该版本随后按用户明确的现场/结果分工，由下面的直接重构替换；旧时间视图和表头趋势接口已删除。

单位与指标名合并；秒到毫秒、比例到百分比仅为显示换算，单元格可展开原始数值、单位、来源、统计窗口和不可用原因。不同 Trial 分区展示；`0`、已有不可用记录的 `N/A` 和未记录统计值的 `—` 保持不同含义。此轮不添加智能推断、不引入依赖，正式事实继续来自 ResultReader。当前实现与验证见 [工作台说明](../workbench.md) 和 [验收记录](../workbench-scene-validation-2026-10-16.md)。

### 后续 Desk 参考与直接重构

用户提供的两张 Desk 截图用于参考信息组织：同一画面用多种图形分别表达状态、变化、组成与对照，并充分利用页面宽度。截图本身不能证明它们的实现、底层框架或实际性能，本轮没有据此声称上游产品具备某种可复用 API。

本项目最终采用两种清晰分工：现场覆盖十四种已存请求时间序列，默认六张核心时间图；结果使用已存目标并发/Request rate/Session rate 与各轮次最终统计。图形按语义选择：负载—吞吐和延迟分位值点图、吞吐—延迟散点图、Token 分组柱图、请求结果堆叠柱图。没有用少量分位值重建直方图或箱线图，重复轮次和未知负载不合并补齐。

原 Grafana 看板经逐项核对仍有 107 个非分组面板，其中 66 张时间图。原生现场恢复正式请求指标入口；服务端缓存、真实投机、PD、GPU、客户端资源、Trace/日志/profile 保留完整同页诊断，不用客户端估算替代服务端采集。此版本已经实现并通过真实已完成 Ollama 结果的只读浏览器验收；准确范围、截图与未验证边界见上述验收记录的“直接重构”一节。
