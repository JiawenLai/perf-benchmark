# Run 统一观测

本文说明可选诊断页和 Grafana 查询。官方数字与验收数字在 [工作台](workbench.md) `http://127.0.0.1:8088/#/runs`，经 ResultReader 读取 SQLite。`/grafana/` 与 `deploy/observation` 不是这条入口，也不是默认推荐栈。Grafana 面板上的 `histogram_quantile` 分位数是估算，可以和 SQLite 正式分位数不一致；禁止把它当作验收或门禁。没有 Docker、诊断端口冲突、缺少 `observation` extra，或采集器 / OTLP 不可达，都不否定已经提交的官方结果。详见[用户手册第 5 节](user-guide.md#5-查看结果)。

[React 压测工作台](workbench.md)中央切换测试过程与正式结果，运行中默认过程、终态默认结果。过程默认展示 TTFT、TPOT、E2E、ITL、每请求输入 token 与每请求输出 token 六项曲线，每图为 mean/P90；桌面默认两行三列，窄屏减少列数并分页。由已保存统计桶驱动的并发流、请求 Top 与资源诊断摘要继续可用。任务导航分为压测现场、测试结果、请求和资源诊断。推理服务、GPU / NPU 和工具自身显示原生趋势。日志、CPU 分析和完整看板打开 Grafana 自己的页面。跳转保留 Run、Trial、时间与请求身份；选择请求后按需读取已提交区间与 Trace 覆盖。

压测现场的「自定义监控曲线」直达设置 → 图表 → 运行监控，可选择指标、统计值、图表类别及行列布局。调整先保留为草稿，保存后仅影响当前浏览器；「使用推荐配置」仍需保存。「运行监控」与「测试结果」独立配置，已有有效偏好继续保留。现场 URL 的临时选择优先于已保存设置，「恢复已保存配置」只清除该 URL 覆盖。

所选轮次的「整个测试时段」在正式汇总提交前显示「实时预览」。TTFT P90、TPOT 均值、ITL 均值和 E2E 均值基于已提交的成功请求，其中 ITL 按实际输出事件间隔数加权。请求吞吐用已提交的成功响应完成数除以已观测时长，时长从最早的请求提交时间（缺失时用请求开始时间）到最近的响应完成时间。正式汇总提交后，卡片切换为正式值。曲线框选只调整趋势的显示时段。

工作台从 `/#/runs` 进入，这是官方结果列表。Grafana 的诊断列表是 `/grafana/d/perf-runs`，只在 Observation 已启动时可用。列表来自结果目录的活动 SQLite 与封存 Parquet 汇总，默认按开始时间倒序，支持名称、Run ID 和状态筛选。点击名称打开该 Run，并携带其实际开始/结束时间；运行中结束时间使用 `now`。从列表切换 Run，或使用带完整时间范围的链接。总览的 Run 名称链接恢复完整 Run 时间范围。

## 部署与本地启动

标准 Docker 部署见 [部署说明](../deploy/README.md)。Grafana 11.6.11、Infinity 4.0.0、Business Table 3.6.1 与 Business Variable 4.1.0 固定版本；Infinity 使用后端 JSON 解析，禁用自动翻完全部分页。查询服务与工具分进程，共享结果卷；Nginx 统一发布工作台入口，查询服务与 Grafana 不直接发布宿主机端口。

本地使用现有结果目录：

```bash
uv run perf-benchmark results serve --root /absolute/results \
  --host 127.0.0.1 --port 8088 \
  --prometheus-url http://127.0.0.1:9090 --tempo-url http://127.0.0.1:3200 \
  --grafana-url http://127.0.0.1:3000
```

Grafana 中 `benchmark-results` 数据源和面板 URL 默认使用 `http://results:8088`。非标准部署须同步设置可达地址及 Infinity allowedHosts。目录必须存在；结果只读挂载必须包含 SQLite 与 WAL，不要把运行中的单个 `.db` 复制出来查询。

## 页面和时间语义

- **一个 Run 页面**：按测试结果、推理服务、GPU 与互联、压测客户端四个来源分区；请求详情与完整统计表在测试结果分区展开。默认 5 秒刷新。
- **正式结果**：运行中时间曲线来自 SQLite 已提交固定桶，封存后来自永久 Parquet 的同一指标点；原五窗口终态统计仍可通过 Metrics API 和离线报告读取，不随框选时段重算。
- **请求下钻**：列表按执行区间与所选时段求交，每页 50 条，按 Trial / Session / Turn 稳定排序；未完成、未提交请求不冒充已完成结果。点击 Turn 在本页选择详情，所有 Attempt 分开显示。

## 请求 Trace

`observation.enabled: true` 启用基础观测，`observation.trace_mode` 默认 `benchmark`，不创建请求 TraceContext、不传播请求 Trace Header、不构造或导出 Span；SQLite、时钟锚点与基础指标继续工作。`observe` 使用 `sample_rate` 采样概要，`debug` 固定全采样并采集前 512 个输出事件。`trace_export: false` 用于关闭 OTLP 导出的开销校准。三个模式均不保存正文；已有结果无法补造当时没有的服务端 Span。

页底诊断区展示采样 Trace，并按其实际开始时间在时间轴上标记。

Prometheus、Tempo、Loki、Pyroscope 配置为7天诊断保留期。平台重启后从各自数据卷恢复；查询服务重新扫描 SQLite 与完整 archive。覆盖查询使用 7 天窗口；正式 Parquet 汇总和既定趋势永久保留，SQLite 与 Parquet 请求明细从 Run.finished_at 起均保留七天。到期请求返回 410/detail_expired；未发布或损坏的汇总保护唯一源副本。诊断策略独立，Trace 查询为空不等于请求未执行。

## 只读接口

HTTP 参数只接受 Run ID 和固定筛选字段，不接受文件路径或 SQL。查询在线程中执行，最多 4 个并发读取，总 pending 上限 32（包含活动读取），超限返回 503。目录索引为内存缓存，每 5 秒刷新，重启可重建；重复 Run ID 返回 409，不能静默选库。

| 路径 | 内容 |
| --- | --- |
| `/api/runs` | `search`、`status`、`page`；Run 列表 |
| `/api/runs/{id}` | Run 时间、状态、恢复时间范围链接 |
| `/api/runs/{id}/trials` | Trial 时间、状态 |
| `/api/runs/{id}/stages` | 八个 Stage 的 Run 级起止事件、状态与单调时钟耗时；不受 Trial/时间筛选裁切 |
| `/api/runs/{id}/metrics` | 正式指标，`trial` 可选。压测现场传入 `preview=scene`、`trial` 和 `window=overall`，运行中的轮次缺少正式汇总时返回实时预览 |
| `/api/runs/{id}/requests` | `trial`、`status`、`turn_id`、`from`/`to` Unix 毫秒、`offset`、`page_size` |
| `/api/runs/{id}/request-top` | 仅接受 `trial`、`from`/`to`；对完整筛选范围按已保存的最终 Turn E2E 降序取前 5 条 |
| `/api/runs/{id}/monitor` | 接受 `trial`、`from`/`to` 和可选的 `group`，预览所选范围末五分钟的诊断样本。概览查询全部组，`group=client`、`group=service` 或 `group=gpu` 只查询并返回对应组 |
| `/api/runs/{id}/turn` | `turn_id`，Turn 详情 |
| `/api/runs/{id}/attempts` | `turn_id`、`offset`、`page_size`，所有 Attempt 分页 |
| `/api/runs/{id}/groups` | 已持久化画像分组，`trial` 可选 |
| `/api/runs/{id}/targets` | 已声明的关联目标 |
| `/api/runs/{id}/coverage` | 采集覆盖；按所选时间查询外部 Prometheus |
| `/api/runs/{id}/annotations` | Trial/准备阶段，`diagnostics=true` 增加最多 50 条已导出 Trace 标记 |

Count 与当前页在同一个 SQLite 读事务内获取，稳定排序。Reader 返回原有指标与 unavailable/reason，HTTP 层不复制公式。接口对元数据使用白名单，不返回鉴权 Header、请求/响应正文或原始错误。

### 单页请求 Top 与资源摘要

`request-top` 排名使用 `ResultReader.request_page(order_by="e2e_desc")`。SQLite 在同一只读事务内恢复已保存的最终 Turn 指标及其相对最终 Attempt 的补丁，再执行全筛选排序与 `LIMIT 5`，只解码返回的五条完整请求。它不对某个 ordinal 分页排序冒充全局 Top，不要求请求被 Trace 采样，也不使用 Attempt 值覆盖 Turn 的显式 null 或 unavailable。仅 E2E `value` 可用且单位属于 `s/ms/us/ns` 的记录参与排序；单位换算只用于排序与显示，返回保留正式原值、单位和可用性。`total` 是筛选范围内已提交请求总数，包含 E2E 不可用的记录，不是排名可用样本数。

当前没有新增排名索引、缓存或持久化副本。全范围排名需要 O(N) 读取成本；单页以快照展示，首次进入视野或切换到未读取的筛选范围时查询一次，后续由“刷新 Top”显式更新，显示查询时间。它不进入 Run 的五秒自动轮询，滚动离开再回来不会反复扫描。请求明细的七天保留期、身份冲突和 404/410 失效规则同样适用于 Top；查询失败不保留旧表格冒充最新快照。

2026-10-17 本地读取成本诊断使用真实 SQLite schema 和 Reader 生成十万条 Turn（数据库 90,472,448 bytes），三次全范围 Top 查询分别为 2.842、2.785、2.615 秒，每次返回五条。该样本说明排名成本不能放入五秒轮询，不是百万行、真实模型服务或测量开销验收。原始诊断和数据库保留在 `/tmp/workbench-desk-top-cost-20261017.json` 与 `/tmp/workbench-desk-top-cost-20261017/results.db`，不纳 Git。

`monitor` 使用与既有 Observation 仪表一致的固定白名单：`perf_benchmark_resource` 中 CPU、RSS、event-loop lag、Writer queued/processing、state age；vLLM/SGLang 运行与等待请求数；DCGM 利用率和显存使用。不接受用户 PromQL、任意指标名或数据源地址，不创建新采集器，不写入正式结果。

每次最多并发查询三组 Prometheus 数据，每次后台请求超时四秒，每份响应在解码前限制为 4 MiB。工具、服务、GPU 组分别最多返回 10、6、4 条系列，每系列最多 60 个点；系列截断在响应中显式标记。摘要只展示部分系列，并提供独立完整监控页入口。选择长时段时，响应明确给出所选时段与实际末五分钟的不同起止时间。

资源系列按 Run 标签关联；`trial` 只保留界面选择语境，不宣称工具或共享服务/GPU 资源由该 Trial 独占，也不从资源 Gauge 推导正式请求指标。系列保留 process、instance、model、engine 或 GPU 标识，不能把不同进程的 RSS 相加声称独立物理内存。前端空状态区分未配置、无样本、保留期外、后端不可达、响应无效；样本落后所选结束时间超过 30 秒时标记落后，不称为实时。缺失值不补零，实际观测到的零值仍显示零。短趋势每条独立纵轴，不用于跨系列比较幅度。

## 验证边界

浏览器模拟数据用于界面跳转、筛选、分页和空状态验证；不能证明真实服务、DCGM 或跨机器时钟同步。性能命令 `uv run python benchmarks/observation.py --dashboard --output /tmp/run-observation.json` 对照相同负载的无观测、基础观测、基础观测加每 5 秒页面查询三个状态，保留每轮数据及现有判定门槛。刷新负载调用真实 HTTP 服务/SQLite，浏览器渲染与完整平台资源开销需另外评估。

时间链接使用 Grafana 的 [全局时间变量](https://grafana.com/docs/grafana/latest/visualizations/dashboards/variables/global-variables/)，`__from`/`__to` 为 Unix 毫秒，`__timezone` 保持当前显示时区。

## 单页四个来源分区与已提交时间桶

当前只部署 `perf-runs` 列表与 `perf-run` 单页。单页包含测试结果、推理服务、GPU 与互联、压测客户端四个来源分区；不同单位分别成图，同单位的相关阶段可同图比较，小屏由 Grafana 自动堆叠。客户端正式趋势覆盖当前 20 项已发布指标，默认选择 `am,p50,p90,p95,p99,min,max,hm`；HM 仅用于有持久化点的请求 Prefill/Decode throughput。服务 Histogram 使用独立统计选择器。工作台的六指标 mean/P90 默认值不限制 Grafana。所有曲线共用 Grafana 时间范围，框选不重算正式窗口表。折叠区保留完整统计、请求、质量、所有 Attempt、Trace 及补充诊断；请求链接保留 Run、Trial、筛选、页码与所选时段，不切换到另一张分析 Dashboard。完整布局见 [Grafana 正式指标访问](grafana-metric-access.md)。

Standard Metrics 新增 `timeline:<start_ns>`：按单调时钟对齐的固定 10 秒桶。请求延迟、token 长度和请求 prefill/decode throughput 按**最终 Attempt 请求开始时间**归桶，仅统计成功 Turn；ITL 分布使用该 cohort 的每个原始输出事件间隔，不能用请求均值的分位数替代。请求 prefill throughput 仍是 prompt tokens / TTFT，包含该请求的客户端等待；不声称是 GPU 纯 prefill 速度。总体 token throughput 按响应完成时间归桶，分母固定 10 秒，首尾不满桶的空闲部分也计入；实际在途并发为桶内时间加权值。运行中尚未覆盖完整桶时并发点标记 `bucket_in_progress`，不把最近占用值外推到未来；终态仅在最后占用为 0 时将桶内剩余时间计为空闲。

每个桶含 mean、P50、P90、P95、P99、min、max，以及原有来源、单位、有效/缺失样本数。它们由 Metrics 的既有 DuckDB 输入派生，经原 Metrics → Saver 队列提交 SQLite；HTTP 层不计算指标。最多每秒发布一次、每次最多四个 dirty 桶，Trial 收尾补齐剩余桶。长请求完成后会回填开始桶，因此运行中曲线是已提交样本，不能当作完整终态统计。没有请求的延迟桶为 unavailable；不补零。旧五窗口及 comparison 公式不变，时间桶不参加它们的平均或比较。

`/api/runs/{id}/series` 接受 `metric`、`statistics`（逗号分隔）、`trial`、`from`/`to`。返回真实桶时间和已持久化点。每次最多读取 80,000 条所选统计点；超过上限明确要求缩短时间范围、减少统计项或选择一个 Trial，拒绝静默截断图表。缺少持久化时钟锚点时返回 `clock_not_observed`，不伪造墙钟位置。时间桶不会再导出为 Prometheus 标签，避免每桶增加永久时间序列；Console/离线 HTML 汇总也不混入时间桶。

服务 Histogram 独立选择 AM 与近似 P1/P5/P10/P50/P90/P95/P99，默认全部启用；无原始 min/max，不用客户端统计项补造服务曲线。Gauge、Counter rate 保持原生含义，不转换成请求统计。服务面板保留实例、模型、rank 等标签，不跨实例平均分位数。PD 传输、Speculative、HiCache 和 LMCache 只有目标实际暴露对应指标时才显示。当前 LMCache 面板针对 `lmcache:` 原生指标；MP 模式使用独立的 `lmcache_mp_*` 指标及启用方式，不能将二者当作别名。

## 输出事件估计

客户端新增 `output_tokens_per_event_estimate = (completion_tokens − 1)/(output_event_count − 1)` 与 `speculative_acceptance_proxy = 1 − 1/output_tokens_per_event_estimate`。沿用首事件近似一个 token 的假设；`output_event_count` 是协议非空输出事件数，不是 TCP/HTTP 原始 chunk 数。合包、服务 flush 策略和 speculative decoding 都可能改变这个值，因此只标为 `estimated_protocol_events`，不能推断是否开启投机，也不是服务端 draft token 接受率。

只对流式文本、usage 报告 completion tokens、事件数大于一且 completion tokens 不小于事件数的样本计算。非流式、非文本、usage 缺失、事件不足或事件多于 token 均保留具体 unavailable reason，不夹紧为 0、不伪造成功样本。Turn/Attempt 保留各自估计，Trial 与时间桶提供可用样本分布。schema 11 / `standard-window-v7` 声明这次新增的测量语义；旧库直接拒绝。

指标名称依据 [vLLM Production Metrics](https://docs.vllm.ai/en/latest/usage/metrics/)、[vLLM speculative metrics 源码](https://github.com/vllm-project/vllm/blob/main/vllm/v1/spec_decode/metrics.py)、[SGLang Metrics Collector](https://github.com/sgl-project/sglang/blob/main/python/sglang/srt/observability/metrics_collector.py) 和 [LMCache Metrics Reference](https://docs.lmcache.ai/production/observability/metrics.html)。部署版本缺少指标时留空，不用其他名字静默替代。

## Stage Event 与阶段耗时

客户端模块的两张表展示八个 Stage 的 `started` 与唯一终态 `completed/failed/cancelled`。
`Run.measurements.stages` 由 Coordinator 的生命周期所有者维护，使用既有
`SaverRuntime.write_run_measurement("stages", ...)` 提交有界快照。无需启用 Observation 或请求 Trace。
HTTP 从 ResultReader 的 Run measurements 读取，直接展示持久化 `duration_s`，不在查询端重算或
按当前墙钟推算运行中耗时。开始/结束墙钟用于查看发生时间；持续时间只使用两个单调时间戳之差。
墙钟回拨可能使显示的 Terminal event 早于 Started event，但不会改变持续时间。

| Stage | 生命周期区间 |
| --- | --- |
| loader | Source 打开前到准备完成；包含流式消费期间的等待 |
| normalization | 创建规范化流前到准备完成；包含上游等待与下游消费 |
| selector | 消费规范化流前到不可变 plans 解码完成 |
| executor | 绑定运行执行能力前到全部 Trial 调度返回，包含 runtime 生命周期 |
| scheduler | 调用 schedule 前到返回，包括 Trial 收尾及调度等待 |
| metrics | 创建 Metrics runtime 前到最终聚合及 runtime close 完成 |
| saver | 建库前到正式结果 finalize 完成；不包含后续诊断补记和连接 close |
| exporter | 调用 export 前到结果校验、artifact 登记与完成事件前 |

这些区间可以重叠，不能相加为 Run 总耗时，也不是线程 CPU 时间或各 Plugin 的独占工作时间。
尤其 Loader/Normalization/Selector 是流式协作，不能将三者当成三个顺序执行区间。
每个 Stage 每个 Run 只有一个生命周期样本，因此展示 duration，不制造 P99 或平均值。
更细的 Metrics/Saver 批处理耗时仍复用既有后台 writer 诊断；不把它们混入生命周期耗时。

每个 Stage 只在开始和终态读单调时钟，成功 Run 共 16 次。阶段快照在已有 writer 队列中提交，
不会逐请求/逐 Turn/逐 chunk 计时、分配事件或发 IPC，也不增加周期扫描任务。Saver 建立前最多暂存
八个阶段记录，建库后一次发布当前快照；因此准备阶段的耗时在建库后可查。如果在 Saver 建库前
失败，仍沿用现有无结果数据库的启动失败边界，不能从之后的 Observer 还原这些记录。

运行中显示 `started`，完成耗时为 null；已有测量但尚未启动的阶段显示 `not_started`；
未记录阶段测量的 Run 显示 `not_recorded`。这两种情况均不补零或从其他时间字段猜测耗时。
表格始终展示本 Run 全生命周期，不受请求状态、Trial 或图表框选范围裁切。
阶段数据新增在现有通用 measurements 中，schema 为 11，请求测量契约仍为 standard-window-v7。
Exporter 自身的最终耗时在 export 返回后补记；导出过程中的 Reader 自然只能看到其 `started` 状态，
SQLite 和在线页面在补记提交后可以看到终值。

## Trace 请求时间线

工作台的运行阶段以“准备数据 / 执行测试 / 收尾结果”折叠展示，展开后查看八个 Stage 的实际生命周期。
顶层当前步骤与 Stage 的 `started` 不等价：Metrics/Saver 会在执行期并行运行，不能把它们开始解释为已经进入收尾。
运行状态由已提交快照驱动，不按固定动画时长推进；阶段未记录、查询陈旧或终态缺失时明确显示未知。
运行中保留真实 1× 更新，结束后显示完整曲线，不提供播放、倍速或回放进度条；减少动效偏好下关闭持续动效。

工作台选中请求后的客户端瀑布图使用 `detail=1&selected_turn=...` 查询。
有已提交请求计时和 Run 时钟锚点时，即使没有启用 Observation/Trace，也显示等待首输出、输出接收和协议结束区间。
区间按 Attempt 折叠，统一时间刻度，选择后查看来源与耗时；长列表只渲染可见行。
它不补造服务端 prefill/decode、不推断运行中请求条、不改变正式 TTFT/ITL/TPOT。
开启诊断且取得有效输出事件时，再细分为诊断输出间隔；未采样、诊断不可达、过期和截断保留独立的覆盖提示。

泳道名称使用从 1 开始的 `Trial 1 / Session 23 / Turn 2` 执行序号。悬浮与「时间线请求来源与覆盖」
表显示来源记录、源 Session/Turn ID 和执行 Turn ID；请求详情链接继续使用完整执行 ID。
来源记录是 `source_order + 1`，表示 Loader 输入记录顺序，不等于文件物理行号。
多轮数据可由同一来源记录生成多个 Turn；循环重放同一来源时执行 Session 不同，不合并泳道。
这些字段从 SQLite 中已有的 Trial、Session 和 Turn metadata 派生，不在收流路径新增命名操作。
Attempt 已提交但 Turn 终态未提交时，显示 `Turn 未提交（内部 ID）`，来源保持不可用；
下次查询到 Turn 后显示正式序号与来源，不解析内部 ID 猜测来源。

需要所有请求进入时间线采样范围时，在 Run 配置中设置：

```yaml
observation:
  enabled: true
  trace_mode: debug
  sample_rate: 1.0
```

这表示 100% 采样，仍遵守每 Attempt 前 512 个输出事件的保留上限，且仅显示已提交结果。
命名和来源关联仅增加读取、组装和展示工作；逐事件时间戳的临时保留、序列化与诊断导出属于新增处理量，不进入 SQLite 正式结果。
Observation 不参与请求收发计时，但运行中查询与其他活跃请求共享机器资源，常开能力需要配对验证。
整场 Run 完成后再查询，不会改变已经冻结的正式测量结果。

可选 Grafana 页面的「请求时间线 · 仅 Trace 开启并采样时采集」使用原生 State timeline，
复用 Infinity 数据源，每个 request 一条泳道，重试在同一泳道内，悬浮区分 Attempt；共享仪表盘的时间框选、Trial、状态及 Turn ID
筛选；「时间线页码」控制每页最多 50 个采样 Attempt，面板内再按 20 条泳道分页。若同一请求的重试跨过查询页边界，只显示当前页已加载的 Attempt。

- 橙色“客户端等待首输出”采用客户端 TTFT 区间，即 request.start 到 first_output；之后每个绿色色块
  是一个相邻输出事件间隔，连续组成 first_output 到 last_output 的客户端输出接收区间。
  不额外绘制输出接收泳道或 TPOT 时间段。悬浮显示区间耗时、Attempt 和来自 Metrics 的 TPOT。
  TPOT 是每输出 token 的平均耗时，只有每个 chunk 恰好一个 token 时才等于 mean(ITL)。
- 输出间隔展示连续输出事件之间的区间；同一次读取可能得到多个输出事件，零间隔保留
  在逐次输出表中，不用最小宽度伪造非零持续时间。一次事件可能包含多个 token。
- 每个已采样 Attempt 最多保存前 512 个时间戳，覆盖表显示保存数、总数和截断状态。
  截断后的区间以灰色显示，覆盖表的首至末输出总区间仍使用原有 first/last 事实，不把灰色区间画成一条 ITL。
- 非流式或非文本响应不提供客户端首输出等待和输出接收区间；不满足正式 ITL 指标条件时，输出事件
  时间仍只作为原始客户端诊断事实。正式统计不随诊断上限或图表框选重算。
- 仅展示已提交的终态 Attempt，运行中的请求不会被猜测或外推到现在。Trace 关闭时采样总览接口
  返回 trace_disabled，不读请求分页；选中请求详情仍读取已有客户端计时。未采样的错误/慢请求仍可有概要 Trace，但没有逐输出序列。
- 所有时间来自同一客户端单调时钟与已持久化 Run 时钟锚点；原始 ns 以字符串展示，避免
  浏览器整数精度损失。图表使用毫秒时间坐标，不能声称具备纳秒显示精度。

`GET /api/runs/{id}/timeline` 返回 items（区间）、outputs（输出时间点）、coverage（采集完整性）
与 summary（采样、分页状态），通过 ResultReader.request_page 过滤采样请求并有界读取。
`detail=1` 显式选择 Turn 时读取其所有已提交 Attempt（每页最多 50 个），不以采样标志过滤重试上下文。
每个 item 提供稳定 `id`、`turn_id`、`attempt`、`phase`、`label`、`source`、起止和持续时间；
组件使用结构化身份关联，不解析中文状态文案。`source=client_observed` 表示持久化客户端概要，
`source=diagnostic_trace` 表示通过 Tempo 验证身份与覆盖的输出事件间隔；诊断事件不等同于 token。
选中 Turn 的详情改为按 Attempt 顺序分页读取全部已提交概要；只有 head-sampled Attempt
拥有逐输出时间戳。未采样的重试保留在上下文中，输出证据状态区分未采样与已采样后截断。
详情超过 50 个 Attempt 时返回 `remaining_attempts`，全部 Attempt 表同时提示仍有未加载页；
前一 Attempt 不在本页时不估算重试间隔。失败、取消与达到配置慢阈值的 Attempt 在表中高亮，
间隔只表示前次结果就绪到本次准入，不冒充 Scheduler 的纯 retry delay。
所选 Turn 的服务端证据仅在 Run 结束后从 Tempo 查询；只有父子链连接到客户端 Attempt 的
SERVER Span 才计为“已取得服务端 Span”。未取得时保留未知语义，不据此断言服务端没有耗时。
该查询最多读取 1,000 个已提交 Attempt，超限时明确返回“父子关系未验证”，不展示部分链路为完整链路。
SQLite schema 11 新增 Attempt 输出时间戳字段；不新增 Run 文件、不新增事件队列、不中转正文。


## 完整统计表与均值口径

在「1.1 完整统计表」展开已持久化结果，在表内切换分布统计、均值口径、数量与速率、窗口对比、请求分组、重复测试六个标签页。表旁的 Business Variable 控件选择统计窗口、对比统计量、分组维度和均值指标范围；这些控件不占用全局筛选栏。「统计窗口」独立于图表时段；框选不重算正式指标。所有表从 ResultReader 派生，不在 HTTP 层计算均值、分位数或窗口。

- 分布主表：指标、单位、n、AM、P50/P90/P95/P99、min/max；表头列管理可展开 eligible_n、std、P1/P5/P10。
- 均值表：AM/TM/HM/TWM；默认仅 TPOT、Prefill/Decode throughput，表旁「均值口径 · 指标范围」可切换为全部分布指标。TPOT 没有 HM，普通分布没有 HM/TWM。TM 按样本值去除两端各10%，不同于 Strip 时间窗口。
- 标量表：每指标一个 value，不放入分位数列。
- 五窗口对比：每行指标与统计量，列为五个实际保存的窗口；「窗口对比统计」只选择分布统计量，标量始终使用 value。
- 请求分组：按「请求分组」选择单维或二维组合；仅展示保存的 TTFT/TPOT/E2E 的 AM/P50/P95/P99，没有 P90。保留 total、eligible、valid 和缺失原因。
- 重复测试：按 comparison_points 定位比较点，每行是原指标的某个统计量在重复 Trial 间的汇总；CV 无量纲，其余统计使用原指标单位。没有重复结果时为空，不将多个独立 Trial 合成新结果。

单元格显示「不适用」表示没有该统计量；「不可用：原因」表示已声明但无法计算。矩阵使用可还原原始数值的文本，不作有效数字舍入，也不将缺失填零；`/metrics?window=...` 返回原始数值，不受显示格式影响。窗口表显示已保存的起止边界、持续时长、可用性与原因。统计值、窗口不可用时均不回退到 Overall。运行中未提交的最终窗口为空，曲线仍可读取已提交的10秒桶。

`GET /api/runs/{id}/statistics` 接受 trial、window、view、statistic、dimension、search；其中 view 为 distribution / distribution_full / means / means_all / scalar / compare / groups / repetitions。`GET /api/runs/{id}/windows` 返回各 Trial 的正式窗口，排除 timeline 桶。请求和 Attempt 的分页、下钻链接保留统计窗口与表旁控件选择。监控曲线的原始时序可使用 Grafana 面板菜单的 Inspect → Data 查看与下载；它受诊断后端保留期约束，不属于永久保存的正式指标表。


### 表内分页与变量作用域

请求列表与所选请求的 Attempt 表采用 Business Table 的 Query 分页，直接更新各自的 offset/page_size 变量；默认每页 50 条，可选 10/20/50/100/1000 条。HTTP 服务与 ResultReader 都限制单页最多 1,000 条。响应中的 pagination 行始终包含 total、offset、page_size，空页也保留真实总数。Infinity 不自动抓取后续页。

请求列表使用 request_offset/request_size，Attempt 使用 attempt_offset/attempt_size；两者互不重置。请求状态或请求 ID 筛选变更重置 request_offset，所选 Turn 变更重置 attempt_offset。输出事件另用 output_page，每页最多 50 个采样 Attempt，与正式 Attempt 表的分页独立。翻页使用插件的局部 URL 更新，保留 Run、Trial、时间范围、统计选择及滚动位置。请求表未启用仅作用于当前页的排序/列过滤，避免将局部结果误认为全局排序。

统计表切换标签在面板内完成。分布与均值表完整展示当前集合；数量与速率、窗口对比、请求分组、重复测试采用已加载汇总结果的 Client 分页，默认每页 20 行，不更改请求 offset。统计窗口、分组维度和均值范围仅参与对应的统计查询；请求列表查询不依赖这些变量。表头的列管理支持选择补充列。


## 结果完整性与趋势桶核对

统计表上方的完整性状态以查询开始时已提交的 Run 状态为准。成功 Run 的 Saver finalization 位于 Metrics 最终统计和结果写入完成之后，才标记「最终结果」。Trial 终态记录可能早于最后一批指标提交，因此单个 Trial 结束不会使运行中的 Run 提前显示最终结果。失败和取消统一显示「保留结果」，保留已提交值但不声称完整；当前视图无记录时另标记 `not_recorded`。`/statistics`、`/metrics`、`/series` 使用相同的 `final / in_progress / partial` 完整性语义；完整性与每个指标自身的 availability 是两件事，最终结果仍可能包含不可用指标。

「1.4 趋势桶明细」显示 [开始,结束) 区间、原始值、单位、有效/预期/缺失样本数、来源、公式版本和不可用原因。明细跟随图表时间范围，但不会改变正式统计窗口。曲线标题区分开始时间归桶、完成时间归桶和时间加权并发；点击曲线值可打开对应指标的桶明细。桶明细中 ITL 的 N 是原始输出事件间隔数，不是请求数；未记录的计数显示缺失，不填零。时间轴用持久化时钟锚点转换到 Unix 时间，显示到毫秒，API 另保留字符串形式的单调纳秒边界和锚点不确定度。

迟完成的请求会更新过去的开始桶，时间轴表示该桶 cohort 的统计而非该瞬间所有请求的实时状态。最终测试结论从完整统计表读取，不能平均桶分位数，不能把框选范围内的趋势数据当作重新计算的正式窗口。结果服务仅作读取和显示，不修改 Metrics 公式、测量时间点、统计窗口或持久化事实。
