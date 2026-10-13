# React + Plotly 专用压测工作台完整实现方案

日期：2026-10-12。代码基线：`e54d5354`。状态：方案，尚未实现。

已确定：Grafana 负责诊断，React + Plotly 负责专用压测工作台；复用 aiohttp 和 ResultReader。本轮只新增本文，不修改生产代码、配置、依赖或测试，不 commit/push。

## 1. 交付目标与职责

交付一个由现有 results 服务承载的工作台：浏览 Run、查看正式指标与已提交趋势、精确分页请求、查看全部 Attempt、比较实验结果，并跳转 Grafana 调查服务/GPU/Trace。提供现有可选控制入口的 React 实现，但只读部署同样能完整浏览结果。

| 所有者 | 职责 |
|---|---|
| Metrics | 原有公式、窗口、统计分母、有效性与比较判定 |
| Saver / ResultReader | 可靠事实、索引分页、精确 total、归档和读取路由 |
| aiohttp results 服务 | 有界线程读取、HTTP 参数校验、展示投影、静态资源 |
| RunControl | 现有 YAML 子进程启动、进程句柄、SIGINT 取消与等待收尾 |
| React | 页面、URL 状态、按需请求、分页与选择、可用性说明 |
| Plotly | 绘制后端返回的数值和时间点，图表交互与图片导出 |
| Grafana 与既有诊断后端 | 服务/GPU、Trace、日志、profiling 和 Nsight 关联探索 |

不引入另一套指标计算、结果 writer、请求采集链或通用任务调度系统。现有 Observer、Alloy、Prometheus、Tempo、Loki、Pyroscope 的职责保持。前端退出不取消 Run；results 服务关闭时取消自己启动的子进程并等待清理，沿用当前行为。

## 2. 当前代码具备的能力与实际缺口

| 当前实现 | 证据 | 本轮实现时的处理 |
|---|---|---|
| aiohttp 创建 results app、现有路由与比较入口 | [http.py](../perf_benchmark/app/results/http.py) | 原 API 复用；增加固定静态资源与工作台信息路由 |
| 目录索引识别活动 SQLite、封存 summary、重复 Run ID | [service.py](../perf_benchmark/app/results/service.py) | 原目录索引、只读方式、错误和身份检查保持 |
| 正式指标、窗口、趋势、请求、全部 Attempt、实验条件 | [queries.py](../perf_benchmark/app/results/queries.py)、[statistics.py](../perf_benchmark/app/results/statistics.py) | React 适配既有 JSON，不新建并行通用 DTO 层 |
| 简易 HTML 工作台：选择 YAML、启动/取消、分页、比较 | [workspace.html](../perf_benchmark/app/workspace.html)、[control.py](../perf_benchmark/app/control.py) | 新工作台完整替换旧 HTML；不长期保留两套网页 |
| Trace 证据、覆盖、Nsight 关联和注释 | [observation.py](../perf_benchmark/app/results/observation.py) | 工作台展示关联状态，深入分析跳转 Grafana |
| 两 Run 比较由 Standard Metrics 完成 | [comparison.py](../perf_benchmark/plugins/metrics/standard/comparison.py) | 直接显示后端差异、条件和判定 |
| 封存后 summary 读取 Parquet，请求下钻读取保留的 SQLite | [parquet_reader.py](../perf_benchmark/plugins/saver/sqlite/parquet_reader.py) | 不把精确请求分页切到 Parquet，不暴露存储私有对象 |
| Docker 独立 results 容器，只读共享结果卷 | [compose.yaml](../deploy/benchmark/compose.yaml) | 保留只读模式，补本机访问工作台的端口和构建产物 |

当前缺少 React 工程、Plotly 图表、统一浏览与交互状态、只读模式网页、浏览器可达的 Grafana 地址、前端构建/打包流水线和浏览器验证。这些是需要新增的工作；数据库能力已经存在。

读取限额按源码描述：`ResultsService.slots=4`；`pending` 最大 32 **包含活动读取**，因此 4 槽位占满时最多 28 个等待。先前文档中的“4 active + 32 waiting”不是代码的实际额度，本方案不增加额度。

## 3. 数据与运行架构

```mermaid
flowchart LR
    B[Benchmark 子进程] --> M[Metrics]
    M --> S[Saver]
    S --> Q[SQLite 可靠提交]
    Q --> R[ResultReader]
    Q --> A[全部收尾及 writer 关闭后同源封存]
    A --> P[永久 Parquet summary]
    A --> D[七天 Parquet details]
    P --> R
    R --> H[独立 aiohttp results 服务]
    H --> U[React + Plotly]
    U -->|可选控制 POST| C[现有 RunControl]
    C --> B
    Q --> O[独立 Observer]
    O --> T[既有诊断后端]
    T --> G[Grafana]
    U -->|Run / 时间 / Trace 导航| G
```

运行中与终态浏览都读取 ResultReader。summary 发布后查询自动采用现有 Reader 路由；前端不按 Run 状态自行指定 SQLite/Parquet，不读取文件路径，不使用用户 SQL。

React 运行在浏览器，服务与发压进程隔离；这不等于资源完全隔离。CPU、RSS、磁盘、WAL 和浏览器同机竞争仍需验收。

## 4. 前端工程与依赖

采用 `React + TypeScript + Vite + React Router + TanStack Query + react-plotly.js/Plotly.js`。工程放在 `frontend/`，单独维护 `package.json` 和 `package-lock.json`；通过 npm 的锁定安装与 CI 构建，不增加 Python Web 框架。

| 依赖 | 必要职责 |
|---|---|
| React / TypeScript | 页面组件和明确的 HTTP 响应类型 |
| Vite | 开发、代码拆分和静态打包 |
| React Router | 路由、浏览器返回、分享同一筛选状态 |
| TanStack Query | 请求去重、数据状态、刷新、失效和 AbortSignal |
| react-plotly.js / Plotly.js | 成熟图表与 React 接入 |
| Vitest、Testing Library、Playwright（开发依赖） | 数据适配、交互和真实浏览器端到端验证 |

不再增加 Redux、额外 Python API 框架或独立 Node 运行服务。50 条默认请求页可用语义化 HTML table；不为服务器分页先引入虚拟表格框架。采用普通 CSS 和共享视觉变量，完整支持键盘、焦点、状态文本和窄屏布局。

依赖的具体版本在实施时验证相互支持的稳定版本并写入 lock，不能凭本方案中的 latest 文档推断本地已安装版本。

建议按职责组织，而非构造通用插件式前端框架：

```text
frontend/
  package.json / package-lock.json / vite.config.ts / tsconfig.json
  src/
    app.tsx
    api/                 HTTP client、既有响应类型和数据查询 hooks
    pages/               Runs、Run、Requests、Compare、Control
    components/          MetricValue、Availability、RequestTable、Plot
    state/               URL 筛选解析和构造
    styles/
  tests/
perf_benchmark/app/results/web.py       静态资源、工作台能力信息
perf_benchmark/app/workbench/           构建产物：index.html 和 assets/
```

图表延后加载，使用 Plotly 的 factory 和满足实际图形的 bundle；不把完整 Plotly 提前送到 Run 列表。传给 Plotly 的数组是查询结果的独立展示对象，避免其交互修改 Query 缓存中的原始响应。缩放状态使用 `uirevision` 等原生机制保持；切换 Run/Trial 时有意重置。

依据：[React 的构建、路由及数据读取建议](https://react.dev/learn/build-a-react-app-from-scratch)、[Vite 后端集成](https://vite.dev/guide/backend-integration)、[React Router HashRouter](https://reactrouter.com/api/declarative-routers/HashRouter)、[TanStack Query 请求取消](https://tanstack.com/query/latest/docs/framework/react/guides/query-cancellation)、[Plotly React 集成](https://plotly.com/javascript/react/)、[Plotly bundle 与交互状态](https://github.com/plotly/react-plotly.js)。

## 5. 页面与端到端交互

采用 HashRouter。浏览器请求固定 `/`，页面状态放在 `/#/...`；无需后端 catch-all 或把未知 API/资源返回成 index.html。

| 页面 | 路由 | 内容与行为 |
|---|---|---|
| Runs | `/#/runs` | 搜索、状态、现有 50 条分页；正式 Run 状态、计数、时间；显示 catalog 错误与重复 ID |
| Run | `/#/runs/:runId` | Run/Trial 选择、正式指标、统计窗口、趋势、八 Stage、有效性/条件、诊断入口 |
| Requests | `/#/runs/:runId/requests` | 精确请求页、状态/Session/Turn/时间筛选、选中 Turn 与所有 Attempt 分页 |
| Compare | `/#/compare` | baseline/candidate、可选 Trial、显式允许变化项、指标/统计/窗口、方向与可选阈值 |
| Control | `/#/control` | 只在服务启用 config-root 时提供；已有 YAML、启动、进程句柄和明确取消 |

页面不是复制 Grafana 的所有面板。正式结果页面优先展示成功/失败/取消、throughput、TTFT/TPOT/ITL/E2E、token、负载资格、条件差异和重复统计。服务/GPU 采样、完整 Trace waterfall、日志、CPU profile 和 Nsight 深入分析进入 Grafana。

### Run 页面

- 顶部展示实际 Run 状态与 `final/in_progress/partial` 结果状态；失败/取消不改成“最终完整结果”。
- 统计区独立选择持久化窗口；时间曲线框选只影响曲线、请求范围和诊断跳转，不重算 KPI/原五窗口。
- 曲线默认显示四项：TTFT、TPOT、请求 throughput、实际在途并发，默认 mean/P99 或对应 scalar。其他图表由用户选择，最多同时启用六个指标。
- 每条曲线保留 Trial、单位、统计项、basis、样本数、source、availability/reason；不跨 Trial 平均 P99。
- Stage 区按已持久化 duration 显示；有重叠，不相加成 Run 总耗时。
- 明细页、比较页和 Grafana 链接都保留选中的 Run/Trial/时间范围。

### Requests 与 Attempt 详情

- 查询参数进入 URL：`trial/status/session_id/turn_id/from/to/offset/page_size`；所选请求与 `attempt_offset` 分开保存。
- 后端固定执行排序；页面不提供只有本页生效、却看似全库排序的列标题操作。增加全局排序能力不属于本次方案。
- 点击 Turn 后查询完整 Turn 详情及对应 Attempt 第一个分页；翻 Attempt 页不重新改变 Turn 页。
- 原始 ID 可复制；展示来源记录、source Session/Turn 与执行身份的区别，不能把来源行号当执行顺序。
- 所有已提交 Attempt 均按既有分页可见；不只显示最终 Attempt 或采样的 Attempt。跨页缺失的 retry wait 使用后端状态，不能把 null 补成零。
- 客户端时间区间可画简单 Plotly 时间条，但只用后端返回的时间投影和 `client_observed` 标签；不命名为服务端 prefill/decode，不自己构建完整 Trace 树。
- 状态、时间或身份筛选变化时 offset 重置为 0；页大小变化也重置。运行中自动刷新当前页，显示“已提交快照”；跨不同 HTTP 请求不承诺冻结整个 Run 的分页会话。

### Compare

发出用户明确选择的现有 POST，显示响应中的 `conditions/load_qualified/repetitions/metrics/quality/source_content`。不能仅依据 delta 给出“优化成功”。

`difference_only/indeterminate/regression/within_threshold` 与后端一致；单位/公式不匹配、不可用、未知条件或负载无效保留原因。阈值为空时不自动填值；允许变化项默认空。零基线比值不可用，不由浏览器改写。

可绘制后端两侧正式值的条形图及条件明确的 latency/throughput 图；这是呈现。未保存原始分布时不生成看似精确的 CDF，也不平均重复 Run 的分位数。曲线比较默认按各自 Run 的既定时间桶展示，若用户切换相对时间，只变更横轴标签并注明基准，不插值或重算桶。

### Control

保持现有 `POST start → process handle`、`POST cancel → cancel_requested`；process handle 不等于 Run ID，进程退出码不等于正式 Run 状态。配置仅选择已有 YAML，不新增配置编辑器、service probe 或任意命令入口。

如果需要“启动后打开 Run”，在应用层通过受控子进程已有结果路径和 Saver 的 `open_reader()/run_ids()` 查询已发布身份，走 ResultsService 的线程/额度边界；给 jobs 响应增加 `run_id`，建库前为 null。只绑定本服务创建的路径；不按文件名猜 Run ID、不读 writer 内部、不采用 stale PID。映射是可重建的展示信息，不新增持久化任务事实。CLI 子进程仍负责所有生命周期。

## 6. HTTP 复用与必要增量

| 接口 | 状态 | 工作台用途 |
|---|---|---|
| `GET /api/runs?search&status&page` | 已有 | 列表、精确当前 total 与 catalog 错误 |
| `GET /api/runs/{id}`、`/trials` | 已有 | 身份、状态、时间、Trial 导航 |
| `/metrics?trial&window`、`/statistics?trial&window&view`、`/windows` | 已有 | 原指标、完整统计表、持久化窗口 |
| `/series?trial&metric&statistics&from&to` | 已有 | 已提交固定桶及可用性，不重算公式 |
| `/requests?trial&status&session_id&turn_id&from&to&offset&page_size` | 已有 | 同读事务的精确 total 与当前请求页 |
| `/turn?turn_id`、`/attempts?turn_id&offset&page_size` | 已有 | 正式 Turn 和完整 Attempt 详情 |
| `/groups`、`/evidence`、`/stages` | 已有 | 画像分组、实验/质量/容量证据、生命周期 |
| `/targets`、`/coverage`、`/server-evidence`、`/diagnostics`、`/annotations` | 已有 | 目标、诊断状态及关联；按用户展开加载 |
| `POST /api/compare` | 已有 | 正式跨 Run 比较，不扩展任意 SQL |
| `/api/control/configs`、`/jobs`、`POST /start`、`POST /cancel` | 已有、可选 | 保留现有控制能力和同源约束 |
| `GET /api/workbench` | **拟新增** | 仅返回 `control_enabled`、浏览器可达的 `grafana_url` 或 null |
| `GET /`、`GET /assets/<固定资源>` | **拟新增/替换** | React 静态入口和资源 |

不新建聚合全页的“万能 summary”接口，不把所有旧投影统一重写。可视化适配层只负责既有字段类型和呈现。对于 `groups` 中 JSON 字符串，前端确定性解码；对于 statistics 中的展示文本保持原文，图形的数值读取 metrics/series。

继续使用既有 ResultReader 契约，**本次不增加 Reader 方法或改变 schema**。明细可用性由真实查询的 HTTP 状态决定；不通过试读全库获取“是否可用”，不把 archive 私有 `info` 字典暴露给 UI。页面可以说明七天保留策略，但不能在查询前宣称源存在或已成功封存。

新增的 `--grafana-url` 是一个可选 CLI 参数，经 `serve/create_app` 传到应用层。它表示浏览器地址，不是 Tempo 或 Prometheus 的内部地址；校验 http(s)、禁止内嵌凭据，支持已有反向代理子路径。未指定时诊断入口明确显示“未配置 Grafana 地址”，不猜 Docker DNS 或端口。没有额外的 YAML 配置层。

### 精确分页约束

默认 50、最大 1,000，offset 与 total 保持当前含义。前端只持有当前页，不全量请求再排序、过滤或计数；不使用 approximate total，不改 cursor/keyset API。

SQLite Reader 的 count、取键与解码仍处于一个读事务；现有单 Trial、尾页反向、中间页基数证明优化均保留。中间页仍有 O(N) 窄索引证明成本，不因换前端宣称常数时间。不同 HTTP 页处于不同读快照，运行中新增提交可能改变后续页，必须明确区别于单次 count/page 的一致性。

超出 total 时显示空页和准确 total，提供用户返回最后一页的操作；不静默循环翻页以制造“有数据”。总数为零时显示 `0 / 0`。Attempt 分页与请求分页分别计算。

## 7. 实时刷新、负载与状态一致性

采用现有 HTTP 的 **5 秒刷新**，不新增 WebSocket、SSE、Hub 或后台每请求事件。当前产品需求可通过已提交结果轮询满足。

- Query key 必须含 Run、Trial、operation、window/statistics、时间范围、status/identity、offset/page_size；compare 的规则与两侧 Trial 也完整区分。
- 浏览器当前页最多四个 API 请求并发；一次刷新批次完成后才调度下次，不使用不断堆积的 setInterval。不因重试开启新的重叠批次。
- 单页面共享查询、复用 TanStack Query 去重；关闭页面/标签时停止其刷新。隐藏浏览器 tab 暂停轮询，重新可见时有界刷新。
- 展开/可见区才加载请求、画像、Stage、诊断；六个可选图表按额度分批。不在后台继续查询所有指标/所有 Run。
- 503 遵守 Retry-After，显示忙碌并退避；其他自动网络重试最多一次，4xx 不自动重试。start/cancel/compare POST 不自动重放。
- 筛选切换取消旧 fetch，旧响应不能覆盖新 Query key。浏览器取消不会立即终止已开始的 SQLite 线程；保留现有 shield 等待读取结束后释放槽位的行为。
- 成功响应更新的是当前页/当前时段，不无限 append。历史桶可能被长请求回填，因此即使图形采用增量更新，也必须按 `(scope_id,window,metric,statistic)` 替换原点。
- 跨接口不承诺同一全局 revision；分别标记最后成功读取时间。终态到达后主动刷新一轮正式指标和当前可见详情，再停止周期刷新；手动刷新仍可检查之后发布的 archive 和诊断状态。
- 时间滚动与固定范围分开：运行中默认 to=now；用户框选后固定范围，后续轮询不把其缩放拉回 now。

缓存仅保存展示响应，不是事实 authority：当前 Run 最多保存四页请求和两页 Attempt，其余 Query 数据短期回收；切换 Run 清理旧请求页和 Plotly 对象，不保留无限 Run 历史。410/409/404 明细错误立即撤下旧详情，不让旧缓存绕过保留期限。错误时保留的正式汇总/趋势标记最后成功读取时间及过期状态，不能冒充刚读到的数据。

## 8. 数值、窗口与图形语义

| 内容 | 必须保持 |
|---|---|
| `MetricPoint` 值与单位 | 原数值不修改；UI 四舍五入只用于短标签，详情保留已有 exact text |
| availability/reason/source/formula_version | 可用性优先于 value；缺失不填 0、不删除不可观测指标 |
| 纳秒 timestamp、时钟 offset/uncertainty | 继续按十进制字符串；确需差值时用 BigInt，先求差再转有限图形尺度；Unix ms 绘图 |
| 已提交 10 秒桶 | 桶 cohort、throughput 完成归桶、并发时间加权与 bucket_in_progress 原样保留 |
| 时间选择 | 请求按执行区间求交；统计窗口由后端指定；框选不重新算 P99 |
| 曲线数据不足 | null 断开曲线、显示 reason，不补零、不 connectgaps 伪造连续证据 |
| 点数上限 | Reader 原 10,000 点检查保持；当前检查发生在 statistics 筛选前，少选 statistic 不保证绕过上限 |
| 页面超限提示 | 要求缩短范围/选择 Trial；不静默截断、抽样或降采样正式点 |
| 总时长与 phase | 正式 duration 采用已持久化指标；墙钟跨度仅标为日期区间，不冒充单调计量耗时 |

Plotly 根据已有值绘图，不计算正式分位数/均值/回归。复制值和图片导出都包含单位、窗口与结果状态；图片是派生展示，不成为并行正式结果文件。若以后要求全量请求散点或 CDF，先明确数据与有界查询契约，不能默认把百万点传进浏览器。

## 9. Grafana 诊断导航

保留现有 `/d/perf-run`、`/d/perf-runs` 和 datasource 查询。新工作台增加“打开诊断”动作，使用配置的浏览器 base URL 与既有后端 `run_url/detail_url` 的受控相对路径；只允许固定 Grafana 路由，使用 URL/URLSearchParams 编码，不拼接未校验的任意跳转。

导航保留 Run ID、Trial、所选 from/to、Turn/Attempt 的相关变量和显示时区。完整 Trace 深链由当前固定 Grafana/Tempo datasource UID 生成并做实际浏览器验证；没有 Trace context、未采样、未导出、诊断过期或服务端 span 未获得时明确显示状态。不能由客户端等待首输出推导服务 queue/prefill/decode。

在现有 Grafana Run 页面增加“打开工作台”关联：URL 采用显式配置的浏览器可达工作台地址并包含相同 Run/Trial/时间，不使用容器内部 `results:8088`。实际看板文件是 `deploy/observation/overview.json`（UID `perf-run`）和 `runs.json`（UID `perf-runs`）；Tempo datasource UID 已是 `tempo`，不建立第二个数据源。

部署使用两个明确的浏览器地址：`GRAFANA_PUBLIC_URL` 传给 results 的 `--grafana-url`；`WORKBENCH_PUBLIC_URL` 传给 Observation 的启动入口。启动时用标准库 JSON 处理固定看板文件中的导航链接，不做全文件字符串替换，不把 Docker DNS 暴露给浏览器；未配置时不生成回链。更新 `start.sh`、compose 和 Dockerfile 的对应脚本复制，保留全部数据源/查询。地址参数只服务导航，不进入 Run 配置、指标或正式事实。

默认使用独立标签页 deep link，保留 Grafana 自身的会话与权限，不为 iframe 开启嵌入或重写 Trace waterfall。跨域诊断数据不从浏览器直接读取 Prometheus/Tempo；已有诊断 HTTP 状态继续由服务端获取。

## 10. 归档、保留与错误呈现

沿用现有七天明细、永久 summary、同源 identity/revision/hash 校验、原子封存和读者租约。页面不触发归档/清理，不改变 finished_at、保留期或 Run 正式终态。

| 返回/情形 | 页面行为 |
|---|---|
| 成功、活动 Run | 展示已提交数据，标记 in_progress 与最后读取时间 |
| 成功、失败/取消 Run | partial，展示保留结果和原原因，不包装为完整成功 |
| 410 / detail_expired | 停止详情轮询并撤下缓存；永久指标、曲线、条件与比较仍可用 |
| 404 / detail_unavailable | 展示源未取得，不标成正常过期；不自动改读 Parquet details |
| 409 / detail_source_changed | 明确源身份变化，停止旧详情，不换库或重试掩盖 |
| Duplicate Run ID / 409 | 展示冲突；不能静默选择一个路径 |
| 无时钟锚点 | clock_not_observed，不用当前墙钟补曲线位置 |
| 损坏/未完成 summary | 保留 catalog 错误提示，原 SQLite 保护/路由由存储层负责 |
| 服务/GPU/Trace 不可达 | 只诊断区不可用，正式结果页面继续工作 |
| 未提供 config-root | 浏览工作台可用，控制入口明确禁用 |
| API 400 / 超 10,000 点 | 显示具体原因，不展示截断后的“完整”曲线 |

Run 已终态不等于封存已发布；前端不新增 FINALIZING 领域状态，也不以进程退出、statistic final 或后台提示替代真实 archive 校验。跨七天没有逐请求明细或永久分布时，任意 CDF/新窗口/新分组重算明确不可用。

## 11. 静态资源、打包与部署

### 服务路由

在 `results/web.py` 挂载固定 `/` 和 `/assets/`，开发/生产都使用同一 React 应用。`control.add_routes` 只拥有控制 API 和生命周期，删除其旧 index handler；删除 `workspace.html`，不添加旧网页 fallback。

API 仍 no-store；只有带内容 hash 的 assets 使用 immutable cache；index.html/workbench 信息不缓存。修改当前 middleware 时明确区分 assets 与 API，不能因为静态资源缓存而缓存请求详情。静态目录固定、禁止目录列表、禁用跟随目录外 symlink；未知 assets 返回 404，未知 API 保持 404。没有产物时明确报“工作台资源未构建”，已有 API 仍按其职责可用，不显示旧 HTML。

### 构建与 Python 分发

前端 build 输出 `perf_benchmark/app/workbench/`。源码与 npm lock 入库；node_modules/构建产物不手工提交。正式 wheel/sdist 与 Docker 发布流程先 `npm ci` 和 build，再由现有 maturin 打包包含 index/assets；更新 `pyproject.toml` 的 include，不改变 Python依赖和 Rust 执行路径。

sdist 必须包含构建完成的静态资源，使从 sdist 安装也不需要运行时联网构建。纯源码开发明确先构建 UI；增加标准发布脚本/CI检查，在资源缺失时阻止发布，而非启动时自动 npm install。安装后的 wheel 验证从包资源目录提供文件，不依赖工作目录或仓库路径。

Docker 增加锁定 Node 镜像的前端 builder 阶段，构建后将产物复制到 Python builder，再执行原 `uv sync --locked --no-editable`。运行镜像仍只有 Python/原生扩展和静态资源，无 Node/npm/Vite 服务。

`.dockerignore` 当前白名单没有 frontend，需要显式允许前端源码/锁文件，排除 node_modules。`.gitignore` 增加前端构建输出和 node_modules；不改变 `.zvec-grep` 管理策略。

### 两个现有部署模式

1. **标准 Docker，只读结果工作台**：现有 results 服务继续挂载只读结果卷，默认发布 `127.0.0.1:8088:8088`；浏览结果和比较、跳转外部 Grafana。不为网页启用控制而把原 results 卷整体改成可写。
2. **现有可选控制模式**：用户显式以 `--config-root` 运行 results 服务，使用具备 CLI/数据集/tokenizer访问条件和可写结果根的环境；保持现有启动/取消契约。远程只读服务不能管理工具容器里另行启动的进程。

完整平台用浏览器可达 Grafana URL；无诊断平台时工作台正式结果浏览仍可用。不增加 Nginx/Node 常驻服务。远程访问沿用受控反向代理或隧道，保留 POST 的 JSON/同源要求；不为了开发放开任意 CORS 或 Origin。开发 Vite proxy 要验证 Host/Origin 与生产 guard 一致，不能通过关闭 same_origin 让比较/控制通过。

## 12. 按文件实施清单

| 路径 | 计划改动 |
|---|---|
| `frontend/**` | React 页面、类型/适配、Query、URL 状态、Plotly、组件与浏览器测试 |
| `perf_benchmark/app/results/web.py` | 新增固定静态入口、资源及 workbench 信息 |
| `perf_benchmark/app/results/http.py` | 挂载 web 路由；静态/API缓存分离；传递浏览器 Grafana 地址 |
| `perf_benchmark/app/control.py` | 移除旧 HTML 路由；可选 jobs→run_id 映射，不改子进程控制事实 |
| `perf_benchmark/app/results/service.py` | 仅在 jobs映射确需时增加受控应用查询；保留 pending/slots、shield和目录索引 |
| `perf_benchmark/app/workspace.html` | 新工作台闭环通过后删除 |
| `perf_benchmark/app/main.py` | 可选 `--grafana-url`；原 serve 命令和行为保留 |
| `pyproject.toml` | 静态文件分发清单，不增加Python Web依赖 |
| `.gitignore` / `.dockerignore` | 前端构建边界与Docker上下文 |
| `deploy/benchmark/Dockerfile` | 前端builder及wheel资源校验 |
| `deploy/benchmark/compose.yaml` / 部署说明 | 本机工作台入口、Grafana浏览器地址，保持只读卷 |
| `deploy/observation/overview.json`、`runs.json`、`start.sh`、`compose.yaml`、`Dockerfile` | 固定看板增加回工作台链接；启动时用JSON处理显式public URL，不重写诊断面板/数据源 |
| `tests/app/`、`tests/observation/` | 静态/能力、参数、只读/控制、错误、HTTP契约验证 |
| `benchmarks/results_refresh.py`及相关测量脚本 | 增加实际工作台请求轨迹作为新候选；保留原工作负载与原判定门槛 |
| `docs/experiments-and-control.md`、`docs/run-observation.md`、部署/用户说明 | 当前网页替换、状态/分页/缓存/保留及启动操作说明 |

不修改 Metrics、SQLite schema、归档编码/清理、请求 Reader SQL、Executor/Rust、scheduler。若实现发现需要改变上述测量或存储边界，先记录具体缺口重新设计，不能把它混入 UI 适配。前端/app展示代码按既有职责分类，不能移动公共代码规避核心 10,200 行门槛。

## 13. 实施顺序与完成条件

每步是最终架构上的可运行增量，最终交付包含全部步骤；不是并行保留旧网页或未来更换后端的临时方案。

| 步骤 | 端到端成果 | 必须通过 |
|---|---|---|
| A | 构建→aiohttp只读入口→Runs→Run指标→请求页→Turn/Attempt | 真API、精确分页、只读无config-root、静态wheel测试；原HTML能力不被提前拆除 |
| B | 固定窗口/桶曲线、URL状态、刷新/取消/错误、诊断关联 | 数值与窗口一致；回填、未知、过期、返回导航；Plotly生命周期 |
| C | 完整Compare与现有可选Control | 条件/有效性/阈值判定一致；句柄/Run身份；明确取消、同源校验 |
| D | 删除旧HTML、Grafana回链、wheel/sdist/Docker/文档 | 非仓库cwd可启动；所有资源在安装包；Docker只读模式完整；无旧网页残留 |
| E | 同冻结数据查询复测、真实浏览器、发压干扰 | 原门槛、重复证据、源hash与结果逐值一致，能力与性能分别验收 |

## 14. 验证与不可放宽的门槛

### 正式数据与分页

继续使用 `/tmp/perf-query-optimization-20261012` 的同一冻结集合，含 varied-100000、edges-64、standard-1000000；执行前确认其72文件清单和SHA-256与现有报告一致。不能重生成数据、增加索引、重封存或用更小数据替代百万页。

以当前已优化实现 `e54d5354` 作为新UI对照；不再拿优化前1.7秒实现当新UI基线。已有头/中/尾页、65返回hash与14边界矩阵、Reader VM预算仍保留；后台源码指纹、测试脚本指纹和每轮原始结果一并保存。

- 精确 total、完整排序、offset/limit、所有字段与原Reader逐值一致，零事实/指标差异。
- 纳秒字符串在浏览器往返无损；有序ID、空值、未知值、浮点原值不被展示适配修改。
- 单/多Trial、多Turn、Attempt/重试、相同/稀疏ordinal、时间交集、状态/Session/Turn筛选和越界页保留行为。
- 继续使用固定4秒HTTP超时；保持现有4活动/32总pending额度。不得修改VM预算或超时来证明通过。
- Reader/HTTP延迟用独立重复进程与配对样本报告中位数/尾部；历史184.395ms是特定冻结形状完整Reader中间页的六样本中位数，不能当任意布局或浏览器渲染保证。

### 归档与真实浏览器

使用临时复制件测试活动WAL、封存发布、summary-only、七天详情过期、损坏、source_changed、重复ID与租约/清理竞争；冻结原件只读。summary/metrics/groups/series/compare在详情过期后依然符合其原可用边界。

Playwright必须连接真实aiohttp及真实SQLite/Parquet查询验证至少一条完整流程，不能全部用API mock代替。独立响应fixture可用于UI状态/错误测试，明确不代表真实GPU/Trace验证。浏览器覆盖：前后返回、分享筛选、空页、刷新回填、反复切Run、慢旧响应、终态重取、410清缓存、取消控制、Grafana实际deep link。

测量浏览器响应字节、图表点数、交互/渲染耗时、长时间heap和Plotly对象释放；不把HTTP<4秒等同于浏览器合格。以当前冻结结果记录首/中/尾页操作，以及5秒刷新、6图与反复导航的稳定性；这些属于新增证据，不替代既有后台门槛。

### 发压干扰

复用 `benchmarks/observation.py` 和真实Go/client_saturation链路，保持同数据/同服务/同并发/速率/采样条件，重复比较：无观测、原有观测、原有观测+实际工作台5秒请求轨迹。已有Grafana刷新负载作为独立既有候选保留，不删减面板请求以美化比较。

现有判定从脚本照搬，不修改：throughput配对中位变化不低于-1%；TTFT/E2E P99变化不高于+2%；loop lag P99不超过10ms；平均在途不低于95%并发；writer、正式事实准确性、结果刷新、采集退化及服务写入增长的原guard全部通过。bootstrap区间跨原阈值或任一guard无效，保留 `inconclusive/regression`，不能只挑最好一轮。

保留Trace全采样输出覆盖guard；缺少Tempo/输出采集等前置条件时报告未完成项，不能删除guard使测试通过。额外记录客户端/results服务CPU/RSS和writer backlog；有界刷新并不自动证明零干扰。

普通行为验证沿用 `uv lock --check`、`uv run pytest`，检查无warning、无旧HTML/fallback残留、核心行数。前端执行锁定安装、typecheck、单元/组件、production build和真实浏览器测试。仅实际修改Executor/Rust时才触发其专项覆盖/原生验证；本方案不涉及这些改动。

## 15. 完成交付物

交付React工作台源码及npm锁、安装包内的静态资源、aiohttp集成、Grafana双向诊断导航、只读和可选控制部署说明、行为/浏览器验证、同冻结数据逐值/性能报告及原始复测证据。

现有 [七天明细/永久summary方案](tiered-result-storage-design-2026-09-30.md)、[正式汇总及分页复测](result-reader-query-optimization-2026-10-12.md)、[中间页续篇](middle-page-query-optimization-2026-10-12.md)、[Run观测语义](run-observation.md) 是不可被前端选型改变的约束。当前本文只是可实施方案，未运行新增前端或声称新页面已通过任何门槛。

2026-10-13 实施记录：工作台、aiohttp 集成、分发和部署已在工作区实现，尚未 commit。上文保留方案提出时的状态；已运行验证与明确未通过项统一见 [实现与验收记录](react-workbench-validation-2026-10-12.md)，使用方式见 [workbench.md](workbench.md)。
