# Observation、TUI、Exporter 与 SQLite 保存范围审阅

日期：2026-09-30。依据当前未提交 schema19 源码；HEAD为 `bddb53f4`。

本次交付分两部分：**诊断后端与查询服务的7天策略已修改；下面的结果数据库收窄是设计建议，尚未实施。** 未commit/push。
用户已明确：旧Run结果库无需保留，直接删除并按新schema建库，不写兼容层或migration。当前工作区没有旧Run主库，已清理两份无人打开的遗留WAL/SHM文件；工具索引与依赖数据不属于Run结果库。下一次Run由Saver创建正式新库，审阅本身不制造Run结果。
全表现状、字段、索引和DDL见[全表审阅](sqlite-all-tables-review-2026-09-30.md)。

## 1. 结论

1. Observation和实时TUI不需要完整运行时对象落盘。正式指标预览需要已提交的指标和状态；资源、队列等诊断使用最新快照。
2. Console/HTML的**指标内容**只依赖低频正式结果；但当前Reader.summary还从Session/Turn实体表计数，删表前要改为明确的已提交结果计数。
3. HTTP工作台和Grafana请求详情目前依赖原始计时、usage、画像等，不能只删数据库列然后声称这些接口不受影响。可以收敛为请求指标详情，把执行时间线和采样输出细节放到诊断区。
4. 最大改进是缩小 `ComputedResultBatch` 中的持久化记录。仅改SQLite布局不能阻止完整事实的构造、编码、连接和恢复。
5. Grafana从不同数据源读数据。诊断保存7天由Prometheus/Tempo/Loki/Pyroscope负责，SQLite正式结果独立保存；两者不能互相替代。

## 2. 当前链路和实际消费

```mermaid
flowchart LR
    E[执行事实与完整样本] --> M[Metrics 精确计算]
    M --> C[完整结果记录]
    C --> S[Saver 单writer]
    S --> DB[(权威 SQLite)]
    DB --> R[ResultReader]
    R --> O[Observer 已提交计数与预览]
    O --> L[run --tui 最新快照]
    O --> P[Prometheus / OTLP]
    R --> X[Console / HTML 汇总]
    R --> A[结果 HTTP API]
    A --> T[tui --url / Grafana 请求查询]
    D[资源 / 队列诊断] --> O
    M --> V[采样输出临时消息]
    V --> O
    P --> G[诊断后端]
    G --> A
```

| 消费者 | 目前真正用到的数据 | 是否需要完整请求事实永久保存 | 收窄后的处理 |
|---|---|---|---|
| 基础Observation计数 | Run/Trial状态、Turn/Attempt最终状态、身份和提交顺序 | 否 | 消费紧凑提交结果，不恢复metadata、plan、profile和全部时间点 |
| Observation指标预览 | 请求指标中的TTFT/TPOT/E2E数值、单位、可用性/原因 | 否 | 仍读Metrics输出；固定桶近似预览不得替代正式分位数 |
| CPU/RSS、writer队列、活动占用、GPU | 最新诊断快照及采样时间、覆盖/丢弃 | 否，当前也不逐点入SQLite | 最新快照和Prometheus；结束保存低频覆盖摘要 |
| 客户端概要Trace重建 | Trace身份、原始概要时间点、状态、指标、usage/部分画像、clock anchor | 当前需要 | 若移到临时诊断路径，明确取消从SQLite重建完整概要Trace的承诺；不得由指标倒推原始纳秒时间点 |
| 输出事件Trace | head-sampled前512个输出时间戳、完整事件数、截断和关联 | 否，schema19已移出SQLite | Observer→Tempo；缺失、过期、截断、不可达独立显示 |
| `run --tui` | Observer快照中的状态、计数、预览、正式MetricPoint、资源新鲜度 | 否 | 不直接访问数据库或runtime；退出显示仍不取消Run |
| `tui --url` 状态/资格/比较 | Run/Trial、条件/来源、资格、正式指标 | 否 | 保持正式结果API |
| `tui --url` 请求列表 | 最小身份/层级关联、状态、来源定位、请求指标和筛选边界 | 否 | 单独的窄分页投影；不能为了列表解码完整记录 |
| `tui --url` / Grafana请求详情 | 当前含计时事件、usage、profile、取消与重试详情 | 当前需要 | 先限定为“指标结果详情”；原始时间线属于诊断能力，不伪造未保存的事实 |
| Console | 汇总、Trial、窗口、比较、条件证据、资格、计数 | 不需要原始请求事实；当前summary计数查询依赖实体表 | 改计数来源后可完全读低频结果 |
| HTML | 正式汇总、分组、窗口/趋势、条件/资格、诊断跳转 | 同上；已不嵌入全量请求 | 继续只导出正式汇总，不把HTTP详情复制进HTML |
| Grafana客户端/服务/GPU曲线 | Prometheus；正式10秒桶另由SQLite `/series` 提供 | 不需要逐采样写SQLite | 分区标注正式趋势和诊断曲线；过期不影响正式趋势 |
| Nsight/日志/Profile | Loki/Pyroscope及外部artifact | 否 | 7天诊断保留；原始Nsight文件由外部artifact生命周期管理 |

### 关键代码证据

- `pipeline/results/metrics.py::_computed()`：完整fact被组装为Session/Turn/Attempt结果；生命周期、request、usage、metadata和plan进入持久化契约。
- `pipeline/results/saver.py::write_results()`：这些记录直接交给writer，不做按最终用途的收窄。
- `plugins/saver/sqlite/__init__.py::read_updates()`：补读身份后调用 `entity_select` / `decode_entities`，恢复完整领域结果。
- `integrations/observation_export.py::LiveSnapshot.consume()`：基础预览仅使用终态、身份及3个指标。`ResultObserver.consume()` 用同页结果构造概要Trace，因此关闭Trace时也付出了宽记录恢复成本。
- `app/live_tui.py::render()`：只消费快照。`app/tui.py::run()`：消费HTTP，不依赖runtime内部对象。
- `app/results/queries.py::query_run()`：`requests`调用 `detail=False`，`turn/attempts`恢复详情；两类读取仍走同一个宽模型的解码流程。
- `plugins/saver/sqlite/__init__.py::summary()`：Session和Turn总数仍使用实体表 `count(*)`，这是一处必须同步修改的间接依赖。
- `plugins/exporter/html/render.py::render_report()`：只遍历 `iter_summary_records()`；`projection()`明确不嵌入请求metadata、正文和错误。

## 3. 建议保存的最小结果

建议保留**全部已执行Turn/Attempt的紧凑指标结果**，不采样、不淘汰请求指标。仅Trial汇总是另一种更小的产品范围，会取消逐请求分析，本建议不自动采用。

### 正式结果必须表达

- Run/Trial的配置、生效条件、来源身份、测量契约、公式/单位、压力资格和部分结果状态。
- 每个已执行Attempt和最终Turn的身份、关联、状态、场景判定以及错误/取消的结果含义。
- Metrics输出的全部指标值，包括ITL和第三方自定义统计字段，以及可用性/原因；不重新运行公式。
- 独立Turn/Attempt结果差异不能因通常无重试而被假定相等。可以共享相同指标集合，差异必须明确恢复。
- Session若有正式指标或插件结果，保留紧凑Session结果；不能把“Session主要用于控制”解释为删除其正式输出。
- 请求分页和时间范围筛选若保留，保存约定的最小时间定位。保留纳秒整数精度，不需要为了筛选保存全套时间点与多套ISO文本。
- 必要来源关联、生效条件定义和插件正式扩展；任意运行时metadata不自动等同正式插件结果。

### 可以结束后释放或移到诊断路径

- 已参与精确公式和资格判断的全套请求原始时间点、occupancy、完整输出样本、调度控制和清理状态。
- 不再支持执行轨迹复核时的完整attempt plan、eligibility/admission/cancel控制过程时间点。
- 已被标准指标表达且不承担独立插件含义的完整usage映射；未知插件字段先审阅，不能默默丢失。
- 完整请求画像若仅用于诊断；用于正式分组/比较的属性必须成为明确的分组/条件结果或最小关联。
- 完整对象metadata和重复执行指纹；按真正的条件内容共享，不能假定整个Run执行条件相同。

**计算过程仍保留需要的原始事实，直到对应计算完成。只改变永久保存范围，不以提前丢样本降低精确性。**

## 4. 当前20表的调整方向

下表是职责建议，不是已切换的物理schema。

| 当前表 | 建议 |
|---|---|
| `artifact_meta` / `result_identity` / `result_state` | 保留测量/布局身份和提交水位；每库一次，成本很小 |
| `runs` / `trials` / `trial_facts` | 保留正式状态、条件、资格与计数；取消不必要的运行时参数副本，插件条件结果仍完整 |
| `sweeps` | 保留搜索/比较的正式结果 |
| `measurements` | 显式限定低频结果证据、Stage状态、clock、诊断覆盖摘要；不允许变成逐采样容器 |
| `metric_windows` / `metric_points` / `grouped_metrics` | 保留正式计算结果，不从诊断系统补算 |
| `metric_definitions` | 保留共享定义和紧凑值结构，避免每请求重复单位/字段名 |
| `error_definitions` | 保留必要错误结果说明的共享定义；完整诊断日志不重复写入 |
| `sessions` | 收窄为必要身份/关联/状态及正式Session指标/扩展；启动控制状态来自运行快照，不持久化整个对象 |
| `turn_keys` / `turns` | 重新设计为最小逻辑请求身份和最终指标结果；Attempt提前提交仍不能制造已执行Turn，是否独立身份表按这一不变量确定 |
| `attempts` | 所有真实Attempt保留，保存紧凑指标和独立状态、错误来源/场景/取消结果；去掉完整plan和重复事实 |
| `request_facts` | 在指标模式下不再保存通用完整事实对象；所需时间定位放到窄结果列，采样Trace关联可放到稀疏诊断关联表 |
| `request_profiles` / `attempt_plans` | 不再为诊断自动永久保存全套；必要条件定义/插件正式结果仍保存，按完整内容关联 |

不要通过“合并成一张巨型JSON表”简化：那仍是同一批宽对象，且损害分页、筛选与类型化读写。
也不采用每指标一行的高频EAV。保留现有紧凑指标集合思想，减少每请求记录中的非结果字段。

### 仍然需要决定指标的保存粒度

“只保存指标”也不等于空间不随请求量增长。以假设持续5000成功Turn/s、一周604800秒为例，共30.24亿Turn：

| 假设完整结果成本 | 一周估算 | 说明 |
|---|---:|---|
| 当前百万fixture摊销867.79B/Turn | 约2.62TB | 按当前fixture增长率外推，不是一周运行实测 |
| 未来完整数据库摊销200B/Turn | 约605GB | 假设预算，不是已实现空间 |
| 未来完整数据库摊销100B/Turn | 约302GB | 假设预算，不是已实现空间 |

因此，如果压测结束后只看Trial汇总/分组/正式趋势，而不看单请求指标，**应该直接取消永久请求级结果**，不能以“请求指标也是指标”保留30亿行。
代价是无逐请求/Attempt/Session查询；Observation实时显示仍可消费临时预览，正式精确指标仍由Metrics计算并保存。
若保留请求级结果，则接受随执行请求数增长，按实际预算验证紧凑布局。两种范围应选定一种正式契约，不预建双后端或隐藏保存模式。

### 索引与分页

- 当前百万离线schema19库867.79MB，其中索引161.46MB；请求事实154.70MB。它们是已归档fixture实测，不是当前改动后的收益。
- 优先保留真实过滤/关联索引，不再为删除的字段/完整对象保留索引。
- 当前深页使用 `LIMIT/OFFSET` 且每页做完整 `count(*)`。百万fixture深页已有秒级P99，应改稳定排序键游标分页；不是只减JSON后就宣称分页改善。
- 游标必须符合Trial/Session/Turn顺序及当前提交语义，不能以业务ordinal代替提交修订号。
- 总数只从一致的已提交结果计数或必要查询获得，不每页扫描全库；重试、部分结果和取消不得混入预建对象数。

## 5. Observation应如何解耦

### 最小改动：先缩窄补读投影

1. 保持同事务提交水位、短读事务、遗漏唤醒后补读、当前行revision语义。
2. 基础Observer只恢复Run/Trial状态、请求身份/终态和预览需要的指标；不读profile、plan、任意metadata、原始时间点。
3. 用户选择请求才按页加载完整的**指标结果扩展**；不恢复一个运行时领域对象来展示几列。
4. 当前终态请求不可变，因此从零重建只累计一次；Session/Run/Trial可变状态按身份替换。继续验证重复提交和分页期间更新。

这是消费接口的职责收敛，不新增正式存储后端、不改八Stage，也不依赖诊断可靠性。

### Trace需要单独处理，不能无声丢功能

目前概要Span从SQLite完整事实重建，输出事件已经从临时消息送Tempo。
若结果库只保留指标，建议把**已采样或满足错误/慢请求预算的概要Span事实**也临时交给Observer，而SQLite保留必要关联与最终覆盖概要。
必须同步明确：

- 诊断消息可能先于SQLite提交，不能证明正式结果已提交。
- 保持有界、非阻塞、可见丢弃和既有采样预算；不把全部请求事实复制到另一个无界队列。
- slow/error/retry和head-sampling的策略仍需要实际结果参与判断，不能只保留head采样后宣称策略不变。
- 独立 `observe` 仍可从紧凑请求指标重建计数/预览和正式值；不再承诺从SQLite补导已删除的原始概要时间线。
- 7天后Trace/Profile/日志可能不可用；正式指标、资格和请求状态继续可读。
- 若希望永久保留概要Trace复核，才针对实际采样请求保留必要概要边界，不能据此保留全部请求的完整事实。

### 运行中预览无需成为永久对象历史

优先用紧凑已提交请求指标补读，保持可靠路径。若大规模Observer重建仍昂贵，再测量是否由Metrics输出低频诊断预览快照。
后者必须标记近似和覆盖，以提交水位说明进度；不能偷偷增加第二套精确公式，也不能把丢弃消息解释成正式事实丢失。

## 6. Grafana的7天：修改范围与生效方式

| 来源 | 修改前 | 本次源码修改 |
|---|---|---|
| Prometheus TSDB | 24h | supervisor启动参数168h |
| Tempo | 24h | block_retention168h |
| Loki | 24h | retention_period168h；index.period仍24h |
| Pyroscope2.2.0 | 未显式设置；v2源码默认31天 | limits.retention_period168h |
| 覆盖API、Run诊断状态提示 | 硬编码一天，第二天不再查询覆盖 | 同一个7天常量；保留期内仍查询真实采集覆盖 |
| Nsight API | 最近24小时导入记录 | 最近7天；仍用真实采集时间展示和跳转 |
| SQLite / 静态HTML / 外部Nsight原始文件 | 不受四信号诊断TTL控制 | 不自动删除、不复制诊断历史 |

配置已写入仓库，但本机Docker daemon未运行，**尚未重建/部署，也没有7天跨时长实测**。
配置在构建时复制到镜像，平台更新需 `bash deploy/observation/deploy.sh up`；只restart旧镜像无效。结果服务的代码通过Benchmark镜像构建更新，具体步骤见[部署说明](../deploy/README.md)。不删除数据卷。

```bash
# 在目标Docker主机，既有deploy/.env已配置后执行：
bash deploy/observation/deploy.sh up
bash deploy/benchmark/deploy.sh up
bash deploy/observation/deploy.sh status
```

清理会受块边界、compactor和删除延迟影响；七天不是到时瞬间删除，也不保证磁盘恰好等于七天载荷。
已被一天策略删掉的旧数据不会因为调整为七天恢复。Pyroscope从默认31天收敛到7天后，较老Profile进入清理。
固定写入率下，Prometheus/Tempo/Loki的稳态数据预算约扩大到七天量级；还要记录索引、WAL、compaction临时空间和空闲页。不能用SQLite每请求字节数推算后端空间。

### 上游核验

- [Loki官方保留说明](https://grafana.com/docs/loki/latest/operations/storage/retention/)：TSDB索引粒度24h，保留由compactor和limits控制，删除异步执行。
- [Tempo2.7.2配置源码](https://github.com/grafana/tempo/blob/v2.7.2/tempodb/config.go)：block_retention控制Trace保留。
- [Prometheus3.2.1启动参数源码](https://github.com/prometheus/prometheus/blob/v3.2.1/cmd/prometheus/main.go)：storage.tsdb.retention.time控制TSDB保留。
- [Pyroscope2.2.0 limits](https://github.com/grafana/pyroscope/blob/v2.2.0/pkg/validation/limits.go)将v2保留配置嵌入limits；[保留实现](https://github.com/grafana/pyroscope/blob/v2.2.0/pkg/metastore/index/cleaner/retention/retention.go)默认31天；[cleaner](https://github.com/grafana/pyroscope/blob/v2.2.0/pkg/metastore/index/cleaner/cleaner.go)有周期和grace period。不能套用v1独有的compactor参数。

## 7. 后续数据库实施顺序和验收

1. **冻结结果用途清单**：逐请求/Attempt指标、独立终态、条件/资格/插件正式扩展保留；原始执行轨迹归诊断。先给旧字段注明删除或转移后具体失去什么能力。
2. **先跑最小端到端**：Metrics输出窄结果→Saver→SQLite→Reader→Console/HTML→Observer/TUI；不增加兼容路径或migration。
3. **切换读取契约**：基础增量投影与单请求指标详情分别定义；补读可靠性、身份占位、冲突和提交确认不变；禁止用运行时计数冒充已提交计数。
4. **分离概要Trace**：验证各采样策略、提交前后关系、故障/拥塞/退出、独立observe和后端过期；更新Grafana时间线状态。
5. **优化实际分页与索引**：稳定键分页、已提交计数、按页批量定义恢复；不得全库物化。
6. **同输入公开结果对账**：所有正式指标、可用性/原因、单位/公式、资格、失败/取消/重试、插件结果逐值一致；被明确删除的原始审计字段不伪装为空值“兼容”。
7. **再做空间/性能对照**：保留失败轮次；SQLite＋WAL＋临时聚合＋导出及诊断后端分别计量；百万离线不能代替一周在线验收。C1000与6500req/s仍按原门槛验证，没有新的已达标结论。

此外，`corpus.compare`当前用逐Turn的execution_fingerprint和画像检查生效执行条件。这是三类展示之外的读取依赖，也必须改为明确的条件定义及请求结果关联；不能为了减metadata无声取消条件核验。

### TypeSafe的边界

按既有TypeSafe技能建议，智能判断可帮助离线枚举“某插件扩展属于正式结果、诊断还是控制过程”的候选，附生产者/消费者证据并由人确认。
SQLite字段删除、公式、游标、采样预算和未知数据处理都是确定性契约，不应交给在线模型决定；本次不增加TypeSafe压测依赖。[官方构建指南](https://docs.typesafe.ai/concepts/how-to-build-with-system-one.md)强调代码拥有工作流、模型只提供窄判断。

## 8. 本次验证

本节记录配置与查询改动的验证，不代表数据库收窄或性能优化已完成。

- `uv lock --check`：通过，81个依赖包。
- `uv run pytest`：**1292 passed，47 skipped，252.01秒，无warning**。外部数据/模型、真实四信号平台及显式性能门槛测试仍按各自条件跳过。
- `uv run pytest tests/observation/test_deployment.py tests/observation/test_results_service.py -q`：24 passed。覆盖多后端策略一致、Loki索引粒度、第2/6天仍查询覆盖、第8天诊断过期但正式请求仍可读、Nsight7天检索。
- `uv run ruff check perf_benchmark/app/results/observation.py perf_benchmark/app/results/projections.py tests/observation/test_deployment.py tests/observation/test_results_service.py`：通过。
- `git diff --check`：通过。核心行数检查10130，不超过10200；本次修改没有涉及Executor/Rust生命周期。
- 全表审阅中的DDL再次与源码核对：20表、186列、30索引、3个终态触发器，结构一致。数据库schema仍为19，本次没有切换持久化范围。
- 官方Pyroscope2.2.0 darwin/arm64 release archive SHA256：`fb513f3d325ae0f84f27f0c5fec7a5911a22fd5d82ba53e68270b262240acf13`，与release digest一致。临时二进制执行 `pyroscope -config.file=deploy/observation/pyroscope.yaml -version` 成功；`-help-all`确认v2 `-retention-period` 默认31d以及metastore清理参数。此为真实配置解析，**不是跨7天存储/清理验收**。
- Docker CLI存在，但 `docker ps` 返回无法连接daemon。本次没有启动、重建或替换部署，没有验证真实后端7天后清理行为。
- 本次没有执行新的C1000或存储吞吐/空间对照，之前未达标项不因此变为通过。
