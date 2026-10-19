# Beszel 对 perf-benchmark 的启发与优化建议

日期：2026-10-19。结论：**有借鉴价值，最值得学的是低成本的诊断采集、按需读取和清晰的资源展示。当前应先修正我们诊断数据的身份与时间语义，再减少查询开销。没有证据支持用 Beszel 替换压测执行、指标或正式结果存储。**

后续已收敛为 [详细改进计划](observation-improvement-plan-2026-10-19.md)，包括分批交付、字段契约、所有消费者、性能对照和验收条件。该方案进一步区分 Prometheus 保存样本的时间与采集器实际采样时间；`timestamp(selector)` 本身不保证设备或采集器内部数据刚更新。

## 1. 比较范围与证据强度

- 本地基线：当前工作区 `b21eb4fe0d82110ac71209682b7142e99c5c379a`。没有同步或修改分支；既有 `AGENTS.md` 和 `frontend/.vitest/` 改动保留。
- Beszel 源码基线：main 的 [`e984ee12081f4e112601c3f718c9d81c112fe718`](https://github.com/henrygd/beszel/tree/e984ee12081f4e112601c3f718c9d81c112fe718)。本次查询到的最新发布版为 [`v0.21.0`](https://github.com/henrygd/beszel/releases/tag/v0.21.0)，对应 `ec96c134660c998f7eb044e349e3715b65733fe1`；main 比该版本多 60 个提交。因此，下文源码设计不一概宣称已包含在发布版中。
- 外部依据采用官方文档和固定源码；本地依据采用当前实现。没有运行 Beszel、真实 Prometheus 故障实验或模型服务性能对照。
- 执行了两个离线生产函数探针：一个确认多主机 GPU 身份冲突；一个确认诊断时间解析行为。后者结合 Prometheus 官方语义判断风险，不能当作真实后端端到端复现。

## 2. 两个产品解决的是什么问题

Beszel 是服务器监控平台：每台机器运行 Agent，由基于 PocketBase 的 Hub 提供集中展示、历史和告警，覆盖主机、Docker、网络等运维信息。官方也提供多用户、OAuth/OIDC、备份和 API。它的“轻量”是官方产品定位，本次没有取得同条件资源占用对照，不能据此估算我们的性能收益。[官方架构与能力](https://beszel.dev/guide/what-is-beszel)

| 维度 | Beszel | 我们当前的实现与取舍 |
|---|---|---|
| 核心对象 | 长期运行的系统、容器和监控目标 | `Run → Trial → Session → Turn`，以及 Attempt 与测量事实 |
| 首要用途 | 看机器状态、历史趋势和告警 | 控制负载，准确计算请求延迟、吞吐、失败和比较结果 |
| 采集边界 | Agent 采集，Hub 管理和展示 | Observer 子进程采样；请求事实由执行、Metrics、Saver 可靠交接 |
| 结果依据 | 周期性资源快照与历史聚合 | 正式结果经 SQLite 提交，由 ResultReader 提供；诊断证据允许缺失 |
| 应用入口 | 集中的系统概览与详情 | 已有 React Workbench、资源摘要和 Grafana 深入诊断 |
| 本次应借鉴的部分 | 采集复用、按需实时订阅、增量历史、缺口展示 | 放在 Observation 和应用层，保持正式测量契约 |

我们的优势是请求事实、统计分母、Attempt/Turn、不可用原因和诊断的责任划分明确；Beszel 的优势在于把常见运维任务做成集中、容易理解的产品。两者有互补空间，不能用系统采样代替请求计时。

## 3. 已经做好的部分，不需要重复建设

1. **独立采集进程。** `ProcessSampler` 从外部采样，已有 `psutil.oneshot()`、`(pid, create_time)` 身份、首次 CPU 样本不可用处理，并将 Observer 与 benchmark 分组。见 [app/observe.py](../perf_benchmark/app/observe.py)，75–121 行。
2. **展示按需更新。** 工作台已有可见区域读取、隐藏页面暂停、5 秒刷新、有界并发、终态停止自动刷新；请求 Top 是独立快照，避免反复扫描大量结果。见 [workbench.md](workbench.md)，59 行，以及 [DeskDiagnostics.tsx](../frontend/src/DeskDiagnostics.tsx)，77–106 行。
3. **数据量已有边界。** 原生资源预览只查所选范围末五分钟，每条序列最多 60 个点，响应另有 4 MiB 限制；对未配置、过期、后端失败有显式状态。见 [monitor.py](../perf_benchmark/app/results/monitor.py)，38–118 行。
4. **复杂诊断已有成熟后端。** 当前部署由一个 Observation 服务容器承载 Grafana、Prometheus、Tempo、Loki、Pyroscope 和 Alloy。一个容器不等于一个进程，也不等于低开销；但不能把我们描述为尚未整合入口的散装工具。见 [compose.yaml](../deploy/observation/compose.yaml) 与 [supervisord.conf](../deploy/observation/supervisord.conf)。
5. **已有库足够完成近期改进。** `aiohttp`、`prometheus-client` 已在依赖中，Observation extra 包含 `psutil` 和 OpenTelemetry；前端已用 React Query 和 Plotly。近期建议不需要引入 PocketBase、新 HTTP SDK 或新图表库。见 [pyproject.toml](../pyproject.toml)，11–37 行和 [package.json](../frontend/package.json)，16–22 行。

## 4. Beszel 源码中值得借鉴的具体模式

以下均来自前述固定 main 快照，代表可研究的实现模式，不是本项目已实现能力。

| 源码模式 | Beszel 的具体做法 | 对我们的启发 |
|---|---|---|
| 系统身份包含设备身份 | GPUManager 在单个 Agent 内管理设备，Hub 写历史时关联 `system`。[GPU](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/agent/gpu.go#L311-L329)、[Hub](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/internal/hub/systems/system.go#L257-L279) | 设备编号不能脱离主机身份使用，直接对应下面的 GPU 串台问题 |
| 把时间缺口表达为数据 | 相邻点间隔超过预期间隔的 1.5 倍时插入 null；图表连接空值是显式选项。[数据处理](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/internal/site/src/components/routes/system/chart-data.ts#L26-L51)、[图表](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/internal/site/src/components/charts/line-chart.tsx#L45-L154) | 让缺口参与绘图；我们应使用实际采样契约判断缺失，不直接复制 1.5 倍阈值 |
| 并发读取复用快照 | Agent 按请求缓存周期保存快照，半周期内视为新鲜；采集受锁保护。[缓存](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/agent/agent_cache.go#L10-L55)、[采集](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/agent/agent.go#L191-L219) | 同一次采集可以供多个视图消费；先检查重复量，确有需要才加有界缓存 |
| 实时采集随订阅生命周期存在 | 有订阅者才启用共享的一秒 worker，无订阅者停止；同一系统尚在采集时不叠加请求。[订阅生命周期](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/internal/hub/systems/system_realtime.go#L81-L153)、[去重](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/internal/hub/systems/system_realtime.go#L157-L206) | 借鉴慢查询不堆积；我们已有前端可见性控制，核心事实采集绝不能随页面关闭而停 |
| 历史只取需要的范围和粒度 | 按系统、类型、时间筛选，仅取所需字段；缓存后从最后一个点继续读。不同时间跨度选择不同历史粒度。[增量读取](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/internal/site/src/components/routes/system/chart-data.ts#L54-L70)、[粒度选择](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/internal/site/src/lib/utils.ts#L128-L176) | 适合未来长时资源历史；当前五分钟、60 点预览已有上限，不必为它重建存储 |
| HTTP 客户端长期复用 | Docker 采集持有复用的 HTTP client 与 Transport。[连接管理](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/agent/docker.go#L652-L728) | 在现有 aiohttp 上做生命周期调整即可，不移植 Go 采集代码 |

需要同时看到它的取舍：实时订阅路径直接广播采集值，普通历史路径默认按 60 秒更新并落库，屏幕实时值不等于分钟历史。[默认周期](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/internal/hub/systems/system_manager.go#L34-L35)、[历史写入](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/internal/hub/systems/system.go#L136-L191)

系统和容器历史以记录数平均、逐级合并，并对不少数值保留两位小数；第一级允许九个分钟点形成十分钟记录。这适合资源趋势展示，不能承担我们的请求分位数或时间加权占用计算。其网络监控保留 count/sum/min/max 再聚合，更值得借鉴统计权重，但仍不能恢复 P99。[聚合计划](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/internal/records/records.go#L41-L69)、[均值处理](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/internal/records/records.go#L496-L510)、[网络聚合](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/internal/records/records.go#L695-L722)

缓存也不保证原始采样新鲜：Beszel GPU 路径某些情况下会沿用上次均值。借鉴快照复用时必须额外保留来源时间与缺失语义。[GPU 采样汇总](https://github.com/henrygd/beszel/blob/e984ee12081f4e112601c3f718c9d81c112fe718/agent/gpu.go#L356-L394)

在核查的普通 system/container 路径中，没有发现带持久 outbox、序号与提交确认的通用离线补传；不能把连接恢复或快照缓存当成可靠结果交接。这也是我们必须继续使用现有正式事实链路的原因。

## 5. 最值得优先改的四项

### A. 修正跨主机 GPU 身份，避免诊断数据串台

**当前证据。** `_gpu_samples()` 用 `UUID or gpu or instance` 作为字典键，随后通过 `setdefault` 保留首次设备身份、更新后续指标。配置允许多个 GPU target。缺少 UUID 时，不同主机同为 `gpu="0"` 会得到同一个键。见 [app/observe.py](../perf_benchmark/app/observe.py)，44–51 行与 [core/observation.py](../perf_benchmark/core/observation.py)，40–44 行。

**实际探针。** 给现有函数模拟 `a:9400` 和 `b:9400`，两者均为 `gpu="0"`、没有 UUID。函数最后只返回一个设备，`instance` 为 A，但利用率、显存、功率均为 B 的值。这个问题已在函数层复现。

**最小完整改法。** 设备身份必须包含来源实例和设备标识；明确必需标签及缺失状态，不通过显示名称推断身份。数值和原始采样时间使用同一规范身份关联。界面始终保留来源，不能把同编号设备合并。

**影响。** 改善多目标诊断正确性；不改变 SQLite 的正式请求指标。补充同编号多主机、字段缺失、不同采样时间及重复序列测试即可，不需要建设主机管理平台。

### B. 区分原始采样时间与查询时间，真实展示缺口

**当前证据。** `monitor()` 对原始 selector 执行 `query_range`，`_series()` 把返回点的时间写入 `last_sample_ms`，再据此计算 30 秒 stale。见 [monitor.py](../perf_benchmark/app/results/monitor.py)，57–69、98–104 行。

Prometheus 的范围查询在固定求值时刻选择此前的样本；求值时刻独立于样本时间。在 lookback 与 staleness 规则允许时，旧样本仍可出现在较新的求值点。因此，用求值时间证明数据新鲜并不成立。这不意味着任何掉线都会被隐藏：stale marker 与 lookback 到期仍会令序列消失。[官方查询语义](https://prometheus.io/docs/prometheus/latest/querying/basics/#staleness)

**实际探针。** `_series()` 收到五秒前的求值点时，输出 `available`，且 `last_sample_ms` 就是该求值时间。响应没有源样本时间，所以函数无法判断它是否来自更旧的采样。源样本旧 120 秒只是用于解释风险的场景，未在真实 Prometheus 上复现。

**最小完整改法。** 保留 `evaluation_at` 与 `sample_at` 的区别，用原始样本时间判断 freshness；没有足够证据就显示未知。Observer 的 GPU 采样已经同时查询 `timestamp(selector)`，并保守使用各字段最早时间，15 秒后标 stale，可复用这项设计，避免另建一套时效规则。[现有实现](../perf_benchmark/app/observe.py)，29–38、53–62 行；[Prometheus timestamp 文档](https://prometheus.io/docs/prometheus/latest/querying/functions/#timestamp)

同时修正趋势图语义：`Sparkline` 当前过滤无效点后用一条 polyline 连接剩余点，不能表达中间缺口。应基于采样证据分段绘制，展示实际时间范围、最新样本年龄和缺失状态；不能通过插值或补零营造连续性。见 [DeskDiagnostics.tsx](../frontend/src/DeskDiagnostics.tsx)，46–73 行。

**影响。** 更可信的诊断会让某些当前看似正常的曲线显示为缺失或落后，这是正确结果。原始时间查询可能增加读取开销，须与连接复用一起验证；不进入请求热路径。

### C. 复用诊断连接，让同轮查询共享求值时刻

**当前证据。** GPU 采样每五秒执行一次，每轮创建一个 `ClientSession`，并发查询三个指标及各自原始时间，共六次请求。`monitor` 和其他诊断 HTTP handler 也按调用创建 Session。见 [app/observe.py](../perf_benchmark/app/observe.py)，23–38、69–72 行；[monitor.py](../perf_benchmark/app/results/monitor.py)，90 行；[results/observation.py](../perf_benchmark/app/results/observation.py)，49、166、214、282、313 行。

**最小完整改法。** GPU 循环持有自己的长期 Session，Workbench 服务持有随应用启动和关闭的 Session；分别明确关闭责任，不跨进程共享客户端。沿用现有超时、响应上限和错误语义。同一轮数值与时间查询使用共同 evaluation time。先保留简单的查询组合，只有实测证明有必要才合并 PromQL。

`aiohttp.ClientSession` 已带连接池，复用它即可，无需引入新库。[aiohttp 官方说明](https://docs.aiohttp.org/en/stable/client_advanced.html#client-session)

**影响。** 可以减少重复连接建立；CPU、延迟和资源节省幅度尚未测量。Observer 进程隔离不代表资源成本为零，仍需检查与压测主进程竞争 CPU/内存的影响。

### D. 先增强资源证据的可解释性，再扩展监控内容

**当前证据。** `ProcessSampler` 忽略子进程枚举失败；单个进程在读取中退出或无权限时，可能让整个资源组本轮没有值。当前仅有数值缺失，难以分辨初次 CPU 采样、进程退出、权限问题或部分覆盖。见 [app/observe.py](../perf_benchmark/app/observe.py)，93–116 行。

**改进方向。** 为资源采样附带有限的可用状态、原因、已采样数量和已知覆盖边界。仅在成员集合可确认时给出期望数量；枚举失败时不能虚构分母。部分进程的 RSS 不能冒充完整 `benchmark_total`，首次 CPU 样本不能补零。

Workbench 已共享所选时间范围，可以继续把请求异常、服务等待队列、GPU 与客户端资源并列展示。资源是 Run 关联证据，不能据此声明某个 Trial 独占设备，也不能把相关性写成故障因果。当前 `monitor` 已明确 `run_resource` 范围，应保留这一点。

## 6. 怎样用 Beszel，哪些内容不应照搬

| 选择 | 建议 | 原因 |
|---|---|---|
| 借鉴采集快照、订阅生命周期和图表缺口处理 | 优先 | 能改进已有 Observation/Workbench，责任范围清楚 |
| Beszel 独立承担实验室主机、容器、磁盘和网络运维 | 有多机器长期管理需求时采用 | 复用成熟产品；保持主机运维与每次 Run 的事实分工 |
| 在我们的仓库复制一套 Beszel Agent/Hub | 当前不做 | 已有 Observer 与诊断后端；会增加身份、鉴权、部署和运维责任 |
| 将正式 Run/Turn 事实迁入 PocketBase | 不采用 | 没有解决现有测量问题，反而引入另一套事实和生命周期 |
| 用监控均值或历史 rollup 推算 TTFT/ITL/P99 | 不采用 | 请求分布、失败分母、窗口与权重不能由系统快照恢复；均值的分位数也不是请求分位数 |
| 因“轻量”直接更换现有后端 | 不采用 | 缺少等能力、等负载性能对照；还需覆盖 Trace、日志、profile 与请求关联 |
| 现在新增通用诊断缓存框架或另一套部署配置层 | 暂不建议 | React Query、点数上限与可见区域加载已存在；先量化重复查询，再决定是否需要服务端短缓存 |

若部署 Beszel，首先作为独立运维工具使用，不导入原始请求正文、鉴权 Header，也不把它的数据库当成正式结果库。需要接入工作台时，先确定系统与设备身份以及时间范围如何对应，再做最窄的导航或只读集成。

## 7. TypeSafe：适合辅助诊断，不适合替换确定性解析

按项目要求评估了 TypeSafe。它建议让代码掌握流程和确定性规则，让模型只回答窄、类型化的语义问题；置信度需要在具体数据集上校准。[官方构建指南](https://docs.typesafe.ai/concepts/how-to-build-with-system-one.md)、[置信度说明](https://docs.typesafe.ai/confidence.md)

**可探索机会：** 在 Run 完成后，或用户主动点击分析时，输入已验证的指标摘要、来源覆盖、脱敏错误片段和时间范围，让 `Choice` 从既定排查方向中选一个优先项，包括“证据不足”；用独立 `Noul` 判断某条日志是否支持一个具体假设。输出只能是附带证据引用的诊断建议，不自动重试、调整调度、修改成功/失败状态或正式指标。

这可以减少未来面对不同推理引擎自由文本日志时不断扩张的关键词规则。但本次没有证据表明项目已存在一大片可直接删除的日志启发式代码，也没有运行 TypeSafe 效果评测；不应为使用 AI 而新建诊断框架。

**应保留确定性实现：** SSE/JSON framing、Prometheus 标签与数值校验、设备身份、时间戳、token usage、统计公式、可用性与存储 schema。此次发现的 GPU 串台和样本时效问题都应通过明确契约修正，模型判断不能代替这种修正。

## 8. 推荐实施顺序与验收

| 顺序 | 完整交付范围 | 验收重点 |
|---|---|---|
| 第一批：诊断正确性 | GPU 来源身份、原始样本时间、缺口展示；同步更新接口、UI、文档与行为测试 | 两主机同编号不混合；旧源样本不因新查询时间变新；缺失/过期不补零；Run/Trial 范围不误归属 |
| 第二批：诊断开销 | Session 生命周期、同轮求值时刻、明确采样失败原因 | 连接建立次数、Observer CPU/RSS、诊断接口延迟下降或至少不退化；关闭恰好一次；超时/后端不可达不改变 Run 事实 |
| 第三批：按需求扩展 | 长期多主机运维接入，或离线智能诊断二选一优先推进 | 前者验证来源与时间关联；后者评估标注样本上的误判、证据不足处理、调用成本与耗时 |

前两批都可以利用现有依赖完成，不改八 Stage 的职责，不增加兼容层、migration 或第二套正式结果。

实施后先运行相关 Observation/Workbench 行为测试，再按仓库要求运行 `uv lock --check`、`uv run pytest`，并按前端现有脚本完成相应验证。只在模型服务和数据集前置条件满足时运行真实模型 E2E。

性能对照需在生产入口、相同数据、负载、采样策略和统计口径下运行；记录客户端与 Observer 的 CPU/RSS、请求吞吐、TTFT/TPOT/E2E P99、loop lag、查询次数及连接次数。可复用 [observer_overhead.py](../benchmarks/observer_overhead.py) 的 off/construct/export 框架，但还需增加“改前/改后、同一 Observation 模式”的直接比较；Trace 开销实验本身不能代替诊断查询优化的验收。沿用现有门槛，保留失败、异常值和 unavailable，不用单次最好结果证明优化。

## 9. 本次交付边界

本次只新增研究文档，未修改业务实现、配置或正式测量定义，未 commit/push。两个离线探针成功；未运行完整测试、真实 Prometheus 故障场景或性能对照。文中的资源与性能收益是待验证目标，不是已取得的结果。
