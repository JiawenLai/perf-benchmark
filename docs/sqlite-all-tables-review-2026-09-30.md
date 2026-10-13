# 当前 SQLite 全表设计审阅：到底保存了什么

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

日期：2026-09-30。工作区未提交，HEAD `bddb53f4`，当前 **schema19 / standard-window-v8 / observation-v2**。
本文件由当前源码生成的 SQLite 结构和已归档的空间记录核对；不是拟议的新布局。本文仅整理审阅，未更改数据库行为、未删除数据、未 commit。

建议阅读顺序：

- 第1–3节：保存范围、空间成本、重复载荷。
- 第5节：20张表的目录和成本。
- 第6–8节：186个字段、JSON结构、30个索引。
- 第10节：按“仅汇总”或“请求级指标”审阅保留范围。
- 附录A–C：完整DDL与约束，供逐表核对。

Observation、两类TUI、Exporter和Grafana的数据消费关系，以及7天诊断保留和数据库收窄建议，见[消费与保存范围审阅](result-consumer-storage-review-2026-09-30.md)。

## 1. 先回答：现在保存的超过“指标数据”吗

**超过。当前保存的是“所有已执行 Session/Turn/Attempt 的完整结果及可追溯事实”，不是只有性能指标。**
此前实施计划包括“全部已执行请求与 Attempt、独立状态、原始计时、精确指标、失败和取消事实继续保存”，当前表结构按这个保留范围实现。
因此即使正式汇总很小，数据库仍会随请求量增长。

实际保存五类东西：

1. **实验上下文与资格**：负载目标、生效条件、来源证据、公式、单位、有效性和重复试验信息。
2. **正式指标**：Run/Trial汇总、精确分组、窗口/趋势，以及每个Session/Turn/Attempt的指标值。
3. **请求与会话明细**：身份、父关联、顺序、状态、文本生命周期、原始计时、usage、场景判定、取消事实。
4. **解释明细的共享定义**：画像、计划、错误、指标结构。
5. **读取基础设施**：当前行revision、补读索引、公开ID唯一索引、父关联/排序索引。

其中第3类和第5类占据主要空间。第2类中的请求级指标嵌在实体表中，不能把“Session/Turn/Attempt表”全部算成无用数据，也不能说“全部指标只占0.71 MB”。

### “只保存指标”必须区分两种目标

| 保留范围 | 永久保存 | 不再支持的能力 | 空间增长 |
|---|---|---|---|
| 仅Run/Trial汇总指标 | 条件/来源、资格、公式/单位、计数、精确汇总、分组和正式趋势 | 每个请求/Attempt/Session下钻、原始计时复核、逐请求错误及取消轨迹 | 随Trial、正式时间桶和分组基数增长，不随每个请求保存明细 |
| 全量请求级指标 | 上述内容＋每个请求/所需Attempt的指标值、最小身份/状态/关联 | 可放弃原始时间点、完整usage/画像/计划、全部metadata和生命周期对象 | 仍随请求数增长，但应显著小于当前完整事实布局；具体大小需原型实测 |
| 当前完整事实结果 | 上述全部明细及可追溯计时 | 当前SQLite可恢复的结果/诊断概要保持完整 | 每请求多实体＋关系＋索引，接近线性增长 |

第一种的数据库不能再声称保留每次请求事实。第二种不应简单删掉实体表里的`metrics_json`；其中包含精确ITL及插件指标，Reader当前不能从最终计时重新生成这些值。
不需要为了**使用已保存的汇总指标**永久保存全部原始事实：正式公式已在Metrics执行并产生结果；审计/下钻是额外产品能力。

### 按结束后的用途分类：运行时需要，不等于需要落盘

**永久保留的依据应是压测结束后约定的消费能力。计算、调度、清理需要某个字段，不能单独成为永久保存它的理由。**
现有Reader能展示某项事实，也不意味着该项事实属于“只保存指标”的必要内容。若不需要这类下钻，应同步收敛Reader、Observation和Exporter，避免为已有展示接口保留整个运行时对象。

| 数据 | 执行/计算时的用途 | 按指标结果目标的处理 |
|---|---|---|
| ready队列、准入gate、任务、连接、正文、清理状态、缓存 | 调度、发送和资源管理 | 只在内存/临时资源中存在；当前也不应进入SQLite |
| 完整输出事件序列、occupancy、DuckDB精确聚合中间投影 | 精确ITL、分布和时间加权指标计算 | 必须完成对应计算再释放；不为以后展示指标保留原始中间态 |
| 原始请求时间点、完整usage、Session/Turn生命周期和执行计划 | 计算正式指标、判定资格、重试/取消控制，以及当前事实下钻 | 指标模式不默认永久保存全套；保留计算后的数值、最终状态和必要资格证据。删除前明确撤销原始计时复核/执行轨迹等读取能力 |
| 完整metadata、画像及逐请求执行指纹 | 准备/协议执行、分组、来源定位、条件核验及插件扩展 | 仅保留约定结果含义需要的部分；共享条件保存一次并关联。未知插件结果扩展须逐项分类，不能把所有metadata直接丢弃 |
| CPU/RSS、队列峰值与趋势、loop lag、诊断Trace细节 | 运行中监控和诊断 | Observation最新快照或诊断后端；SQLite仅保留需要随结果解释的低频概要、覆盖与丢弃信息 |
| 每请求/Attempt指标值 | 请求级分析、失败定位、重试分析 | 若保留请求级结果，保存紧凑数值及最小身份/状态/关联；不需要搭配全套原始事实才能读取指标 |
| 正式汇总、分组、窗口/趋势、条件、来源、单位/公式、资格 | 结果判读、跨Run比较、报告 | 永久保存；仍须限制无必要的分组基数与展示副本 |

建议的职责边界是：

```text
请求执行事实 / 样本 / 调度过程
  -> Metrics：精确计算、资格与正式统计
     -> 最小结果记录：指标值 + 必要身份/最终状态 + 条件/资格证据
        -> Saver -> SQLite -> ResultReader / Exporter
  -> Observation：最新状态、资源采样及外部诊断
```

**当前代码还不是这个窄结果契约。** `pipeline/results/metrics.py` 的 `_computed()` 把原始事实组装成包含生命周期、request、usage、metadata、plan等内容的完整结果记录；`pipeline/results/saver.py` 的 `write_results()` 把这些记录直接交给writer。因此主要问题是“结果记录定义得过宽”，分表、去重或压缩只能降低这份宽记录的成本。

本节是保留范围审阅，尚未改变生产契约。后续若收敛为指标结果，应先确定是否保留逐请求/Attempt指标，再同步修改结果契约、写入、Reader和展示消费者；不影响Metrics对原始事实的计算精度，也不把诊断消息当成正式指标。

## 2. 你贴的空间表是什么意思

你贴的是 **schema18百万请求离线fixture**：Session、Turn、Attempt各100万，没有重试。总库912,482,304 B（912.48 MB）。
“Turn与身份关联”包含Turn表、`turn_keys`以及这些表的索引；Session/Attempt分类也包含所属索引。不是单纯JSON或指标载荷大小。
MB在本文统一按1,000,000 B，MiB另行标明。不是十分钟实测，也不是所有真实负载的固定比例。

| 分类 | schema18旧记录 | 当前schema19记录 | schema19比例 | 解释 |
|---|---:|---:|---:|---|
| Turn与身份关联 | 364.73 MB | 381.21 MB | 43.93% | 最终请求行＋独立身份＋父关系＋唯一/补读索引 |
| Session | 188.92 MB | 212.13 MB | 24.44% | 每会话完整状态、生命周期、指标＋3个索引 |
| 请求事实 | 154.70 MB | 154.70 MB | 17.83% | 原始时间点、输出/usage等，不是请求/响应正文 |
| Attempt | 105.85 MB | 118.80 MB | 13.69% | 每次执行状态、指标、取消、计划关联＋2个索引 |
| 正式指标/分组/窗口/趋势 | 0.71 MB | 0.67 MB | 0.08% | 低频正式统计；不包含实体表内的请求级指标 |
| 永久通知历史 | 97.35 MB | **0 MB，已删除** | 0% | 原逐实体通知及键索引，schema19没有此表 |
| 其他上下文/字典/数据库结构页 | — | 0.28 MB | 0.03% | 版本、Run/Trial、共享定义、低频测量和结构页 |
| 完整文件 | 912.48 MB | **867.79 MB** | 100% | 包含全部索引及SQLite空间开销 |

当前30个索引合计 **161.46 MB（18.61%）**，其中revision补读索引合计45.06 MB。
所以删除97.35 MB通知历史后没有直接减少97.35 MB：新的revision列与索引也占空间，最终比schema18少44.69 MB（4.90%）。

### 三个术语

- **Session**：一个会话，可能含多个串行Turn；即使只有单Turn，现在也保存独立Session结果。
- **Turn**：一个逻辑请求的最终结果；重试后以最终Attempt决定主要请求指标，Turn独立生命周期与资格等待仍另外保存。
- **Attempt**：一次真实HTTP尝试。一次成功且无重试的Turn也有1条Attempt；重试时更多。

百万单Turn请求因此至少有100万Session＋100万Turn＋100万Attempt＋约100万Turn身份，以及本fixture中可共享的请求事实。
这比“100万行指标”多；而“只保存一组Trial汇总”甚至不需要这100万行指标。

## 3. 为什么明细这么大：看到的实际字段

下面使用相同离线事实生成器另做 **1000请求临时审查fixture**，不是性能对照，也不把其字段长度冒充百万库列级空间实测。
TEXT长度指`length(CAST(column AS BLOB))`的平均值，不含SQLite记录头、整数编码、页、索引；与完整文件字节不能直接等同。
百万空间记录本身只有表/索引级`dbstat`，没有全列级空间归因。

| 表.字段 | 1000请求平均TEXT字节 | 内容/用途 |
|---|---:|---|
| `turns.metadata_json` | 92.00 B | fixture固定包含execution_fingerprint的64位hex及键名；每Turn重复 |
| `turns.started_at` | 25.00 B | ISO领域时间文本 |
| `turns.finished_at` | 32.00 B | ISO领域时间文本 |
| `turns.measurements_json` | 20.00 B | 如[1,{"lifecycle":{}}]，保留存在性与扩展包装 |
| `turns.metrics_json` | 54.80 B | 指标定义ID＋相对Attempt的补丁，或完整值 |
| `sessions.session_id` | 16.89 B | 公开文本ID；唯一索引再保存此键 |
| `sessions.metrics_json` | 13.00 B | session_duration和session_turns两个已计算值 |
| `sessions.measurements_json` | 16.00 B | 如{"lifecycle":{}}，固定ns另存列 |
| `attempts.metrics_json` | 52.00 B | 该尝试的完整紧凑指标值 |
| `request_facts.usage_json` | 59.00 B | 如prompt_tokens/completion_tokens/total_tokens，键名每请求重复 |
| `request_facts.extension_json` | 2.00 B | 标准fixture是{}，扩展可增加 |

这些是可审阅的实际成本：

- **固定执行指纹仍逐Turn保存**：fixture每行metadata92 B，仅这段JSON文本按百万行就是92 MB量级；这是固定fixture载荷推算，不是实测删除收益。
  实际OpenAI Chat Executor记录它供`dataset compare`检查生效执行条件；若改为条件定义＋引用，必须按实际内容确认，不能假设一个Run内恒定。
- **生命周期有多种表示**：Turn既有`started_at/finished_at`文本，又有原始纳秒生命周期，再保存`start_ns/end_ns`查询投影。
  文本与ns边界用途不同，不能假定逐值等价；查询投影则确实可从保存的生命周期字段表达。仅指标结果模式通常不需要保留整套生命周期。
- **usage固定键仍重复**：当前以JSON映射保留完整服务器usage及未知扩展；本fixture59 B/请求。
  如果需求仅输入/输出token指标，可保留类型化计数与来源/可用性，评估取消完整usage对象；不能把本地估算混成服务器实测。
- **公开ID有表＋唯一索引两份成本**：当前内部已用INTEGER，但公开Session/Turn文本ID仍存表及唯一索引；与“给每次Attempt生成UUID”无关，Attempt没有独立UUID。
- **指标复用也不是始终发生**：1000请求fixture中400条Turn写入时还没有最终Attempt基值，因此保存独立指标而非复用。
  Attempt随后提交不会修改已终态Turn。这与结果交接的批次边界/顺序有关，不是指标公式要求每次都存两份；后续可单独评估可靠交接顺序。
- **有索引页空余**：schema19百万库`sessions_revision`占19.43 MB，其中dbstat页内空余约8.25 MB；这是索引的实测空间成本，不是额外Session事实。
- **字典去重不保证字典很小**：画像、计划、错误或插件定义若高基数，每种不同内容仍需一份；本fixture共享度高，不代表真实不同prompt的画像也只有一行。

没有保存请求正文、响应正文、原始SSE或全量输出事件数组。完整ITL/occupancy用于Metrics精确聚合的状态在临时DuckDB中，聚合结束清理，不在下面SQLite表里。
CPU/RSS/队列/loop lag/GPU逐点采样也不在Run SQLite里；只有少量诊断配置/覆盖摘要可进入`measurements`。

## 4. 关系总览

当前共 **20张表、186个物理列、30个索引、3个不可变约束触发器**；还存在SQLite自身的隐式rowid/结构页，不新增业务层级。

```mermaid
flowchart TD
    R[runs] --> TR[trials]
    TR --> TF[trial_facts]
    TR --> S[sessions]
    S --> K[turn_keys: 身份]
    K --> U[turns: 最终结果]
    K --> A[attempts: 每次尝试]
    U --> A
    U --> F[request_facts: 原始事实]
    A --> F
    F --> P[request_profiles]
    A --> AP[attempt_plans]
    S --> E[error_definitions]
    U --> E
    A --> E
    S -. 指标JSON引用 .-> D[metric_definitions]
    U -. 指标JSON引用 .-> D
    A -. 指标JSON引用 .-> D
    M[metric_points / grouped_metrics] --> D
    R --> M
    R --> W[metric_windows]
    R --> O[measurements: 条件/低频事实]
    R --> SW[sweeps: 决策]
    H[artifact_meta / result_identity / result_state] -. 版本与补读 .-> R
```

实体`metrics_json`中的定义ID由writer/Reader管理，不是SQLite外键。`metric_points/grouped_metrics.definition_id`才有SQL外键。
Turn和Attempt仅在同一Turn内请求事实**完整内容相同**时共享`fact_id`；并未建设全局请求对象去重。
`turn_keys`是身份占位，不能当成已经执行/失败的Turn。只有`turns`才是正式最终Turn结果。

## 5. 全部表目录与空间

表空间与索引空间分列；以下是schema19百万fixture的已归档实测。
“指标模式取舍”仅供审阅，不表示代码已删除对应能力。

| 表 | 角色 | 表自身MB | 所属索引MB | 当前保存原因 / 指标模式取舍 |
|---|---|---:|---:|---|
| `artifact_meta` | 布局/计量版本 | 0.0082 | 0.0000 | 保留版本信息，但无需为它增加请求行 |
| `result_identity` | 数据库身份 | 0.0082 | 0.0000 | 无增量读取时可取消；空间极小 |
| `result_state` | 当前提交水位 | 0.0082 | 0.0000 | 实时结果补读需要；仅最终报告可以取消该机制 |
| `runs` | Run摘要 | 0.0082 | 0.0164 | 保留最小Run上下文和结束状态 |
| `trials` | Trial摘要与实验条件 | 0.0082 | 0.0246 | 保留目标条件、汇总计数和资格关联 |
| `trial_facts` | 目标负载与有效性证据 | 0.0082 | 0.0246 | 应保留，否则无法判断压力/重复试验是否有效 |
| `sweeps` | 搜索/SLO决策结果 | 0.0082 | 0.0164 | 使用搜索/SLO能力时保留；不是普通请求明细 |
| `metric_windows` | 正式统计窗口 | 0.0082 | 0.0164 | 保留；展示降采样不替代正式统计 |
| `metric_points` | Run/Trial/比较的正式指标、趋势点 | 0.3113 | 0.2949 | 保留；这是用户所说汇总指标的主体 |
| `grouped_metrics` | 正式分组指标 | 0.0246 | 0.0164 | 保留已要求的分组；组数取决于维度基数 |
| `metric_definitions` | 共享指标定义 | 0.0328 | 0.0082 | 保留单位、公式、来源、可用性结构；可精简编码而不删含义 |
| `measurements` | 低频事实/扩展容器 | 0.0082 | 0.0164 | 按键审阅保留条件/资格；诊断概要可独立取舍 |
| `sessions` | 每个会话的当前完整结果 | 140.3535 | 71.7783 | 仅汇总指标不需要完整会话行；请求级指标也不一定需要这些生命周期/metadata字段 |
| `turn_keys` | 独立Turn身份与父关联 | 32.0143 | 48.8817 | 指标明细可用更窄关联；仅汇总可完全取消 |
| `turns` | 每个逻辑请求的最终完整结果 | 287.5556 | 12.7631 | 保留请求级指标时可改为窄指标结果；仅汇总可取消此明细 |
| `attempts` | 每次真实尝试的完整结果 | 91.2261 | 27.5743 | 是否保留逐Attempt指标与诊断应单独确认；只需总体指标时保存其正式聚合即可 |
| `request_facts` | 原始请求测量事实 | 154.6977 | 0.0000 | 只保存已计算指标通常不需永久保留全部原始时间点/usage对象；移除将失去事后核对细节 |
| `request_profiles` | 无正文实际画像 | 0.0082 | 0.0082 | 保留分组结果与最小生效条件，不必保留所有请求画像明细 |
| `attempt_plans` | 尝试控制计划 | 0.0082 | 0.0082 | 普通汇总不需要；需要精确取消/SLO证据时保留对应结果或最小计划 |
| `error_definitions` | 错误文本字典 | 0.0082 | 0.0082 | 按错误类别汇总可以更小，但会失去逐请求原始错误描述 |

## 6. 全部物理字段

- 下表“DDL可NULL”按SQL声明/SQLite行为列出；不表示公共Host允许空的业务ID。
- INTEGER PRIMARY KEY若以NULL插入会分配整数身份，落盘主键不是NULL；TEXT PRIMARY KEY在此DDL未显式加NOT NULL时，SQL声明与Host身份不变量不同。
- `_ns`为客户端计时纳秒（正式运行通常是单调时钟）；映射到墙上时间需要ClockAnchor。`_at`为ISO生命周期文本。
- nullable不能被0替代。presence mask用于恢复“未提供”与“明确NULL”的区别。
- 下面20张表的所有列均列出；JSON插件扩展允许任意规范键，不能声称一个有限字段表能枚举所有第三方扩展。

### 6.1 `artifact_meta` — 布局/计量版本

- 生产/消费：Saver创建数据库；Reader启动校验。
- 基数与生命周期：固定1行；不是每请求写入。
- 指标模式审阅：保留版本信息，但无需为它增加请求行。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `schema_version` | INTEGER | 否 | — | 版本 | 物理布局版本，当前19；旧库拒绝 |
| `measurement_contract` | TEXT | 否 | — | 版本 | 计量契约版本，当前standard-window-v8 |

### 6.2 `result_identity` — 数据库身份

- 生产/消费：Saver创建；Observer/Reader绑定游标。
- 基数与生命周期：固定1行，数据库级随机身份不是百万请求UUID。
- 指标模式审阅：无增量读取时可取消；空间极小。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `database_id` | TEXT | 否 | — | 补读 | 一次创建的数据库身份，32字符hex；防止跨库使用游标 |
| `observation_contract` | TEXT | 否 | — | 版本 | 补读/观察契约，当前observation-v2 |

### 6.3 `result_state` — 当前提交水位

- 生产/消费：SQLite writer；Observer周期补读。
- 基数与生命周期：固定1行，事务更新；没有通知历史。
- 指标模式审阅：实时结果补读需要；仅最终报告可以取消该机制。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `id` | INTEGER | 自动分配 | PK1 | 补读 | 单例键，CHECK(id=1) |
| `revision` | INTEGER | 否 | — | 补读 | 数据库最后已提交水位；一次有实际变化的事务推进一次 |

### 6.4 `runs` — Run摘要

- 生产/消费：Coordinator/Saver；Console/HTML/结果服务。
- 基数与生命周期：通常1行；当前状态更新。
- 指标模式审阅：保留最小Run上下文和结束状态。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `run_id` | TEXT | 是 | PK1 | 条件 | Run公开身份；关联一次实验 |
| `name` | TEXT | 否 | — | 条件 | 显示名称，不是指标值 |
| `status` | TEXT | 否 | — | 事实 | 独立生命周期或执行状态；失败/取消不改写为成功 |
| `created_at` | TEXT | 否 | — | 条件 | Run创建ISO时间 |
| `preparing_at` | TEXT | 是 | — | 条件 | Run准备开始ISO时间 |
| `started_at` | TEXT | 是 | — | 事实 | 领域生命周期开始时间的ISO文本；不是TTFT/E2E原始计时点 |
| `finished_at` | TEXT | 是 | — | 事实 | 领域生命周期结束时间的ISO文本 |
| `error` | TEXT | 是 | — | 明细 | 错误文本；低频Run/Trial没有复用请求错误字典 |
| `counts_json` | TEXT | 否 | — | 汇总 | Run维护的实体/状态计数；低频汇总 |
| `revision` | INTEGER | 否 | —；DEFAULT 0 | 补读 | 此当前行最近一次实际变化的提交修订号；补读辅助，不是指标 |

索引/唯一约束：`runs_revision` (revision)；`sqlite_autoindex_runs_1` (run_id) UNIQUE。

### 6.5 `trials` — Trial摘要与实验条件

- 生产/消费：Scheduler/Host；比较、报告、TUI。
- 基数与生命周期：每个Trial一行；更新为最终状态。
- 指标模式审阅：保留目标条件、汇总计数和资格关联。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `trial_id` | TEXT | 是 | PK1 | 条件 | Trial公开身份；关联一次负载条件/重复试验 |
| `run_id` | TEXT | 否 | — | 条件 | Run公开身份；关联一次实验 |
| `name` | TEXT | 否 | — | 条件 | 显示名称，不是指标值 |
| `ordinal` | INTEGER | 否 | — | 定位 | 实体在父层级内的业务顺序；不是提交顺序 |
| `status` | TEXT | 否 | — | 事实 | 独立生命周期或执行状态；失败/取消不改写为成功 |
| `parameters_json` | TEXT | 否 | — | 条件 | 本Trial参数与生效request_parameters；不是请求正文 |
| `metadata_json` | TEXT | 否 | — | 扩展 | 来源定位、执行条件及插件metadata；具体键由生产者定义 |
| `started_at` | TEXT | 是 | — | 事实 | 领域生命周期开始时间的ISO文本；不是TTFT/E2E原始计时点 |
| `finished_at` | TEXT | 是 | — | 事实 | 领域生命周期结束时间的ISO文本 |
| `error` | TEXT | 是 | — | 明细 | 错误文本；低频Run/Trial没有复用请求错误字典 |
| `session_count` | INTEGER | 否 | — | 汇总 | Session总计数 |
| `turn_count` | INTEGER | 否 | — | 汇总 | Turn总计数 |
| `succeeded_turns` | INTEGER | 否 | — | 汇总 | 成功Turn数 |
| `failed_or_cancelled_turns` | INTEGER | 否 | — | 汇总 | 失败及取消Turn合计 |
| `revision` | INTEGER | 否 | —；DEFAULT 0 | 补读 | 此当前行最近一次实际变化的提交修订号；补读辅助，不是指标 |

SQL外键：`run_id` → `runs.run_id`。

索引/唯一约束：`trials_revision` (revision)；`trials_run_order` (run_id, ordinal)；`sqlite_autoindex_trials_1` (trial_id) UNIQUE。

### 6.6 `trial_facts` — 目标负载与有效性证据

- 生产/消费：Scheduler事实＋Metrics资格；比较和Exporter。
- 基数与生命周期：每个完成/取消/失败Trial一行。
- 指标模式审阅：应保留，否则无法判断压力/重复试验是否有效。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `trial_id` | TEXT | 是 | PK1 | 条件 | Trial公开身份；关联一次负载条件/重复试验 |
| `load_profile_json` | TEXT | 否 | — | 条件 | 明确的负载模型、目标并发/速率及到达参数 |
| `resource_limits_json` | TEXT | 否 | — | 条件 | ready/pending容量等调度边界 |
| `comparison_group_id` | TEXT | 是 | — | 条件 | 所属比较组，独立于请求身份 |
| `comparison_axis_name` | TEXT | 是 | — | 条件 | 比较轴名称 |
| `comparison_axis_value_json` | TEXT | 是 | — | 条件 | 轴值，保留整数/浮点/字符串类型 |
| `comparison_axis_unit` | TEXT | 是 | — | 条件 | 比较轴单位，允许未知 |
| `repetition_index` | INTEGER | 否 | — | 资格 | 当前重复试验序号 |
| `expected_repetitions` | INTEGER | 否 | — | 资格 | 预定重复数 |
| `scheduling_json` | TEXT | 否 | — | 资格 | offered/admitted/completed、运行边界、drain、需求耗尽与终止事实 |
| `validity_requirements_json` | TEXT | 是 | — | 资格 | 窗口、样本、时长、scheduler lag和负载容差要求 |
| `validity_json` | TEXT | 是 | — | 资格 | Metrics生成的资格判定、原因和证据 |
| `execution_status` | TEXT | 否 | — | 资格 | 执行是否成功/失败/取消/未知；与测量资格分开 |
| `revision` | INTEGER | 否 | —；DEFAULT 0 | 补读 | 此当前行最近一次实际变化的提交修订号；补读辅助，不是指标 |

SQL外键：`trial_id` → `trials.trial_id`。

索引/唯一约束：`trial_facts_revision` (revision)；`trial_facts_comparison` (comparison_group_id, comparison_axis_name)；`sqlite_autoindex_trial_facts_1` (trial_id) UNIQUE。

### 6.7 `sweeps` — 搜索/SLO决策结果

- 生产/消费：Scheduler；搜索结果与比较展示。
- 基数与生命周期：每次搜索决策一行，不随普通请求逐条增长。
- 指标模式审阅：使用搜索/SLO能力时保留；不是普通请求明细。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `run_id` | TEXT | 否 | PK1 | 条件 | Run公开身份；关联一次实验 |
| `sequence` | INTEGER | 自动分配 | PK2 | 条件 | Sweep决策顺序，不是请求通知序号 |
| `payload_json` | TEXT | 否 | — | 决策 | 完整SweepRecord：阶段、边界、SLO证据、资格等 |
| `revision` | INTEGER | 否 | —；DEFAULT 0 | 补读 | 此当前行最近一次实际变化的提交修订号；补读辅助，不是指标 |

SQL外键：`run_id` → `runs.run_id`。

索引/唯一约束：`sweeps_revision` (revision)；`sqlite_autoindex_sweeps_1` (run_id, sequence) UNIQUE。

### 6.8 `metric_windows` — 正式统计窗口

- 生产/消费：Metrics；窗口查询和正式趋势。
- 基数与生命周期：每个scope/window一行，时间桶可被更新。
- 指标模式审阅：保留；展示降采样不替代正式统计。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `run_id` | TEXT | 否 | PK1 | 条件 | Run公开身份；关联一次实验 |
| `scope` | TEXT | 否 | PK2 | 条件 | 指标或测量所属层级，具体允许范围由生产者决定 |
| `scope_id` | TEXT | 否 | PK3 | 条件 | 对应Run/Trial/comparison等范围的公开身份 |
| `window` | TEXT | 否 | PK4 | 指标 | 窗口标识，如overall/last30s/timeline:* |
| `start_ns` | INTEGER | 是 | — | 指标 | 正式窗口原始起点，允许不可观测 |
| `end_ns` | INTEGER | 是 | — | 指标 | 正式窗口原始终点 |
| `duration_s` | REAL | 是 | — | 指标 | Metrics计算的正式窗口时长，秒 |
| `availability` | TEXT | 否 | — | 指标 | available/unavailable等可用性事实；未知不填零 |
| `unavailable_reason` | TEXT | 是 | — | 指标 | 不可观测/缺失的原因 |
| `revision` | INTEGER | 否 | —；DEFAULT 0 | 补读 | 此当前行最近一次实际变化的提交修订号；补读辅助，不是指标 |

SQL外键：`run_id` → `runs.run_id`。

索引/唯一约束：`metric_windows_revision` (revision)；`sqlite_autoindex_metric_windows_1` (run_id, scope, scope_id, window) UNIQUE。

### 6.9 `metric_points` — Run/Trial/比较的正式指标、趋势点

- 生产/消费：Metrics；Exporter/比较/统计API。
- 基数与生命周期：每个scope/window/metric/statistic一行；按窗口增长。
- 指标模式审阅：保留；这是用户所说汇总指标的主体。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `run_id` | TEXT | 否 | PK1 | 条件 | Run公开身份；关联一次实验 |
| `scope` | TEXT | 否 | PK2 | 条件 | 指标或测量所属层级，具体允许范围由生产者决定 |
| `scope_id` | TEXT | 否 | PK3 | 条件 | 对应Run/Trial/comparison等范围的公开身份 |
| `window` | TEXT | 否 | PK4 | 指标 | 窗口标识，如overall/last30s/timeline:* |
| `metric` | TEXT | 否 | PK5 | 指标 | 指标名称；不是指标数值 |
| `statistic` | TEXT | 否 | PK6 | 指标 | am/p99/n等统计项名称 |
| `value` | REAL | 是 | — | 指标 | Metrics输出的该统计项数值；NULL保持未知 |
| `availability` | TEXT | 否 | — | 指标 | available/unavailable等可用性事实；未知不填零 |
| `unavailable_reason` | TEXT | 是 | — | 指标 | 不可观测/缺失的原因 |
| `valid_sample_count` | INTEGER | 是 | — | 指标 | 有效样本数 |
| `expected_sample_count` | INTEGER | 是 | — | 指标 | 预定/应有样本数 |
| `missing_sample_count` | INTEGER | 是 | — | 指标 | 缺失/失效样本数 |
| `definition_id` | INTEGER | 否 | — | 指标 | 关联metric_definitions，恢复单位、来源、公式等 |
| `revision` | INTEGER | 否 | —；DEFAULT 0 | 补读 | 此当前行最近一次实际变化的提交修订号；补读辅助，不是指标 |

SQL外键：`definition_id` → `metric_definitions.id`；`run_id` → `runs.run_id`。

索引/唯一约束：`metric_points_revision` (revision)；`sqlite_autoindex_metric_points_1` (run_id, scope, scope_id, window, metric, statistic) UNIQUE。

### 6.10 `grouped_metrics` — 正式分组指标

- 生产/消费：Metrics；画像分析/分组报告。
- 基数与生命周期：每个维度组/窗口/指标一行。
- 指标模式审阅：保留已要求的分组；组数取决于维度基数。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `run_id` | TEXT | 否 | PK1 | 条件 | Run公开身份；关联一次实验 |
| `trial_id` | TEXT | 否 | PK2 | 条件 | Trial公开身份；关联一次负载条件/重复试验 |
| `window` | TEXT | 否 | PK3 | 指标 | 窗口标识，如overall/last30s/timeline:* |
| `dimensions_json` | TEXT | 否 | PK4 | 指标 | 分组维度键值组合，不是逐请求metadata快照 |
| `metric` | TEXT | 否 | PK5 | 指标 | 指标名称；不是指标数值 |
| `sample_count` | INTEGER | 否 | — | 指标 | 组内样本数 |
| `eligible_sample_count` | INTEGER | 否 | — | 指标 | 符合统计资格的样本数 |
| `valid_sample_count` | INTEGER | 否 | — | 指标 | 实际有有效数值的样本数 |
| `statistics_json` | TEXT | 否 | — | 指标 | Metrics保存的精确组统计值 |
| `unavailable_reasons_json` | TEXT | 否 | — | 指标 | 各不可用原因与样本数量 |
| `definition_id` | INTEGER | 否 | — | 指标 | 关联metric_definitions，恢复单位、来源、公式等 |
| `revision` | INTEGER | 否 | —；DEFAULT 0 | 补读 | 此当前行最近一次实际变化的提交修订号；补读辅助，不是指标 |

SQL外键：`definition_id` → `metric_definitions.id`；`trial_id` → `trials.trial_id`；`run_id` → `runs.run_id`。

索引/唯一约束：`grouped_metrics_revision` (revision)；`sqlite_autoindex_grouped_metrics_1` (run_id, trial_id, window, dimensions_json, metric) UNIQUE。

### 6.11 `metric_definitions` — 共享指标定义

- 生产/消费：Saver编码Metrics输出；Reader恢复。
- 基数与生命周期：每种完整定义一行；请求集合与汇总定义共用此表。
- 指标模式审阅：保留单位、公式、来源、可用性结构；可精简编码而不删含义。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `id` | INTEGER | 自动分配 | PK1 | 关联 | 整数内部主键；不生成请求UUID |
| `digest` | BLOB | 否 | — | 共享 | 完整规范payload的SHA-256二进制摘要；只定位候选，不代表内容相等 |
| `payload` | TEXT | 否 | — | 共享 | 完整规范编码内容；按各字典的专门结构解释 |

索引/唯一约束：`metric_definitions_digest` (digest)。

### 6.12 `measurements` — 低频事实/扩展容器

- 生产/消费：Host/Coordinator/Hook配置事实；Reader/Exporter/Observer。
- 基数与生命周期：按(scope,id,name)保存当前值；不是采样点队列。
- 指标模式审阅：按键审阅保留条件/资格；诊断概要可独立取舍。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `run_id` | TEXT | 否 | PK1 | 条件 | Run公开身份；关联一次实验 |
| `scope` | TEXT | 否 | PK2 | 条件 | 指标或测量所属层级，具体允许范围由生产者决定 |
| `scope_id` | TEXT | 否 | PK3 | 条件 | 对应Run/Trial/comparison等范围的公开身份 |
| `name` | TEXT | 否 | PK4 | 条件 | 低频测量键，如evidence/lifecycle/stages/diagnostics/observation |
| `value_json` | TEXT | 否 | — | 扩展 | 该键的完整值；允许插件扩展，不逐点写CPU/RSS采样 |
| `revision` | INTEGER | 否 | —；DEFAULT 0 | 补读 | 此当前行最近一次实际变化的提交修订号；补读辅助，不是指标 |

SQL外键：`run_id` → `runs.run_id`。

索引/唯一约束：`measurements_revision` (revision)；`sqlite_autoindex_measurements_1` (run_id, scope, scope_id, name) UNIQUE。

### 6.13 `sessions` — 每个会话的当前完整结果

- 生产/消费：Engine启动＋Metrics终态；层级、取消和会话分析。
- 基数与生命周期：每个实际执行Session一行，启动更新终态。
- 指标模式审阅：仅汇总指标不需要完整会话行；请求级指标也不一定需要这些生命周期/metadata字段。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `id` | INTEGER | 自动分配 | PK1 | 关联 | 整数内部主键；不生成请求UUID |
| `session_id` | TEXT | 否 | — | 定位 | Session公开ID；另有整数id和唯一索引 |
| `trial_id` | TEXT | 否 | — | 条件 | Trial公开身份；关联一次负载条件/重复试验 |
| `ordinal` | INTEGER | 否 | — | 定位 | 实体在父层级内的业务顺序；不是提交顺序 |
| `status` | TEXT | 否 | — | 事实 | 独立生命周期或执行状态；失败/取消不改写为成功 |
| `started_at` | TEXT | 是 | — | 事实 | 领域生命周期开始时间的ISO文本；不是TTFT/E2E原始计时点 |
| `finished_at` | TEXT | 是 | — | 事实 | 领域生命周期结束时间的ISO文本 |
| `error_id` | INTEGER | 是 | — | 明细 | 关联error_definitions的错误描述；本实体状态仍独立 |
| `metadata_json` | TEXT | 否 | — | 扩展 | 来源定位、执行条件及插件metadata；具体键由生产者定义 |
| `measurements_json` | TEXT | 否 | — | 扩展 | 已抽出固定列之后的生命周期/插件测量剩余结构 |
| `metrics_json` | TEXT | 否 | — | 指标 | 已计算指标的紧凑值及定义引用；不是整套展开的Metric对象 |
| `turn_count` | INTEGER | 否 | — | 汇总 | 该Session含有的Turn数 |
| `measure_mask` | INTEGER | 否 | — | 恢复 | 固定测量字段的presence位图；区分字段不存在与显式NULL |
| `m_lifecycle_started_ns` | INTEGER | 是 | — | 事实 | 本实体测量生命周期起点；原始ns，与request_facts的请求阶段边界独立 |
| `m_lifecycle_completed_ns` | INTEGER | 是 | — | 事实 | 本实体测量生命周期终点；原始ns，与request_facts的请求阶段边界独立 |
| `m_target_ns` | INTEGER | 是 | — | 事实 | Session计划目标时间；原始ns，与request_facts的请求阶段边界独立 |
| `m_offered_ns` | INTEGER | 是 | — | 事实 | Session offered时间；原始ns，与request_facts的请求阶段边界独立 |
| `m_admitted_ns` | INTEGER | 是 | — | 事实 | Session准入时间；原始ns，与request_facts的请求阶段边界独立 |
| `revision` | INTEGER | 否 | —；DEFAULT 0 | 补读 | 此当前行最近一次实际变化的提交修订号；补读辅助，不是指标 |

SQL外键：`error_id` → `error_definitions.id`；`trial_id` → `trials.trial_id`。

索引/唯一约束：`sessions_revision` (revision)；`sessions_trial_order` (trial_id, ordinal)；`sqlite_autoindex_sessions_1` (session_id) UNIQUE。

### 6.14 `turn_keys` — 独立Turn身份与父关联

- 生产/消费：Saver；Attempt先到、父子恢复、排序。
- 基数与生命周期：每个已产生结果的Turn一行；不是预建未执行Turn结果。
- 指标模式审阅：指标明细可用更窄关联；仅汇总可完全取消。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `id` | INTEGER | 自动分配 | PK1 | 关联 | 整数内部主键；不生成请求UUID |
| `turn_id` | TEXT | 否 | — | 定位 | Turn公开ID，唯一；对应已产生结果的身份 |
| `session_key` | INTEGER | 否 | — | 关联 | sessions.id；允许Attempt先提交时仅建立身份 |

SQL外键：`session_key` → `sessions.id`。

索引/唯一约束：`turn_keys_session` (session_key, id)；`sqlite_autoindex_turn_keys_1` (turn_id) UNIQUE。

### 6.15 `turns` — 每个逻辑请求的最终完整结果

- 生产/消费：Engine/Metrics；请求列表/详情、画像、比较。
- 基数与生命周期：每个已执行Turn一行；终态不可变。
- 指标模式审阅：保留请求级指标时可改为窄指标结果；仅汇总可取消此明细。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `id` | INTEGER | 自动分配 | PK1 | 关联 | 同时是内部主键与turn_keys.id外键，无第二个Turn UUID |
| `ordinal` | INTEGER | 否 | — | 定位 | 实体在父层级内的业务顺序；不是提交顺序 |
| `status` | TEXT | 否 | — | 事实 | 独立生命周期或执行状态；失败/取消不改写为成功 |
| `started_at` | TEXT | 是 | — | 事实 | 领域生命周期开始时间的ISO文本；不是TTFT/E2E原始计时点 |
| `finished_at` | TEXT | 是 | — | 事实 | 领域生命周期结束时间的ISO文本 |
| `error_id` | INTEGER | 是 | — | 明细 | 关联error_definitions的错误描述；本实体状态仍独立 |
| `estimated_input_tokens` | INTEGER | 是 | — | 画像 | 本地输入token估计；不作为服务器实测usage |
| `reference_output_tokens` | INTEGER | 是 | — | 画像 | 数据集提供的参考输出长度 |
| `requested_output_tokens` | INTEGER | 是 | — | 条件 | 请求目标输出长度 |
| `fact_id` | INTEGER | 是 | — | 关联 | 关联一份request_facts，保存实际请求事实 |
| `final_attempt_id` | INTEGER | 是 | — | 关联 | 指标差异合并基值的Attempt；Turn先提交时可为NULL |
| `measurements_json` | TEXT | 否 | — | 扩展 | 已抽出固定列之后的生命周期/插件测量剩余结构 |
| `metrics_json` | TEXT | 否 | — | 指标 | 已计算指标的紧凑值及定义引用；不是整套展开的Metric对象 |
| `metadata_json` | TEXT | 否 | — | 扩展 | 来源定位、执行条件及插件metadata；具体键由生产者定义 |
| `scenario_passed` | INTEGER | 是 | — | 明细 | 场景期望是否满足，nullable 0/1；不覆盖HTTP执行状态 |
| `start_ns` | INTEGER | 是 | — | 查询 | 查询辅助起点：total_started_ns，否则生命周期started_ns；存在重复表示 |
| `end_ns` | INTEGER | 是 | — | 查询 | 查询辅助终点：生命周期completed_ns；存在重复表示 |
| `measure_mask` | INTEGER | 否 | — | 恢复 | 固定测量字段的presence位图；区分字段不存在与显式NULL |
| `m_lifecycle_started_ns` | INTEGER | 是 | — | 事实 | 本实体测量生命周期起点；原始ns，与request_facts的请求阶段边界独立 |
| `m_lifecycle_completed_ns` | INTEGER | 是 | — | 事实 | 本实体测量生命周期终点；原始ns，与request_facts的请求阶段边界独立 |
| `m_total_started_ns` | INTEGER | 是 | — | 事实 | Turn总时长计时起点；原始ns，与request_facts的请求阶段边界独立 |
| `m_eligibility_started_ns` | INTEGER | 是 | — | 事实 | Turn资格等待起点；原始ns，与request_facts的请求阶段边界独立 |
| `m_eligibility_finished_ns` | INTEGER | 是 | — | 事实 | Turn资格等待终点；原始ns，与request_facts的请求阶段边界独立 |
| `m_eligibility_target_ns` | INTEGER | 是 | — | 事实 | Turn资格等待目标时间；原始ns，与request_facts的请求阶段边界独立 |
| `m_dependency_ready_ns` | INTEGER | 是 | — | 事实 | Turn依赖就绪时间；原始ns，与request_facts的请求阶段边界独立 |
| `revision` | INTEGER | 否 | —；DEFAULT 0 | 补读 | 此当前行最近一次实际变化的提交修订号；补读辅助，不是指标 |

SQL外键：`final_attempt_id` → `attempts.id`；`fact_id` → `request_facts.id`；`error_id` → `error_definitions.id`；`id` → `turn_keys.id`。

索引/唯一约束：`turns_revision` (revision)。

### 6.16 `attempts` — 每次真实尝试的完整结果

- 生产/消费：Executor/Engine/Metrics；重试、失败、取消、Trace。
- 基数与生命周期：每个实际Attempt一行；重试增加行数。
- 指标模式审阅：是否保留逐Attempt指标与诊断应单独确认；只需总体指标时保存其正式聚合即可。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `id` | INTEGER | 自动分配 | PK1 | 关联 | 整数内部主键；不生成请求UUID |
| `turn_key` | INTEGER | 否 | — | 关联 | turn_keys.id，属于同一逻辑Turn |
| `attempt` | INTEGER | 否 | — | 定位 | 该Turn中的尝试序号；公开身份是(turn_id,attempt)，无独立UUID |
| `status` | TEXT | 否 | — | 事实 | 独立生命周期或执行状态；失败/取消不改写为成功 |
| `error_id` | INTEGER | 是 | — | 明细 | 关联error_definitions的错误描述；本实体状态仍独立 |
| `error_origin` | TEXT | 是 | — | 明细 | 错误来源，区别transport/策略等语义 |
| `fact_id` | INTEGER | 否 | — | 关联 | 关联一份request_facts，保存实际请求事实 |
| `metrics_json` | TEXT | 否 | — | 指标 | 已计算指标的紧凑值及定义引用；不是整套展开的Metric对象 |
| `scenario_passed` | INTEGER | 是 | — | 明细 | 场景期望是否满足，nullable 0/1；不覆盖HTTP执行状态 |
| `trigger_ns` | INTEGER | 是 | — | 明细 | 取消/故障注入触发时间，原始ns |
| `decision_ns` | INTEGER | 是 | — | 明细 | 执行控制决策时间，原始ns |
| `applied_ns` | INTEGER | 是 | — | 明细 | 取消/故障实际应用时间，原始ns |
| `plan_id` | INTEGER | 否 | — | 明细 | 关联本Attempt的attempt_plans |
| `revision` | INTEGER | 否 | —；DEFAULT 0 | 补读 | 此当前行最近一次实际变化的提交修订号；补读辅助，不是指标 |

SQL外键：`plan_id` → `attempt_plans.id`；`fact_id` → `request_facts.id`；`error_id` → `error_definitions.id`；`turn_key` → `turn_keys.id`。

索引/唯一约束：`attempts_revision` (revision)；`sqlite_autoindex_attempts_1` (turn_key, attempt) UNIQUE。

### 6.17 `request_facts` — 原始请求测量事实

- 生产/消费：Executor/Engine；Metrics可追溯核对、概要Trace、下钻。
- 基数与生命周期：同Turn完全相同的请求事实复用；不同Attempt/事实仍独立。
- 指标模式审阅：只保存已计算指标通常不需永久保留全部原始时间点/usage对象；移除将失去事后核对细节。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `id` | INTEGER | 自动分配 | PK1 | 关联 | 整数内部主键；不生成请求UUID |
| `present` | INTEGER | 否 | — | 恢复 | REQUEST_COLUMNS＋profile/trace_context的presence位图 |
| `attempts` | INTEGER | 是 | — | 事实 | 这份请求事实对应的Attempt编号/尝试计数；用于最终Attempt关联 |
| `response_mode` | TEXT | 是 | — | 事实 | stream/non_stream等响应形式；影响指标可用性 |
| `target_ns` | INTEGER | 是 | — | 事实 | 请求计划目标时间，客户端计时ns |
| `offered_ns` | INTEGER | 是 | — | 事实 | 请求进入offered状态的时间，ns |
| `admitted_ns` | INTEGER | 是 | — | 事实 | 实际准入时间，ns |
| `started_ns` | INTEGER | 是 | — | 事实 | 请求发送/开始计时点，对应RequestMeasurements.started_ns |
| `first_output_ns` | INTEGER | 是 | — | 事实 | 首个输出时间，早于协议解析/诊断/数据库处理 |
| `last_output_ns` | INTEGER | 是 | — | 事实 | 最后一个输出时间 |
| `response_completed_ns` | INTEGER | 是 | — | 事实 | 响应完成边界时间 |
| `http_status` | INTEGER | 是 | — | 事实 | 实际HTTP状态码，未知为NULL |
| `output_event_count` | INTEGER | 是 | — | 事实 | 输出事件数，不等同token数 |
| `output_chars` | INTEGER | 是 | — | 事实 | 输出字符数；不保存输出正文 |
| `finish_reason` | TEXT | 是 | — | 事实 | 协议返回/确定的结束原因 |
| `output_kind` | TEXT | 是 | — | 事实 | text/non_text等输出类型 |
| `result_ready_ns` | INTEGER | 是 | — | 事实 | 结果可交接时间；Trace概要/分析使用，不纳入HTTP TTFT/E2E |
| `profile_id` | INTEGER | 是 | — | 明细 | 关联实际生效的request_profiles；NULL表示未知或未提供 |
| `trace_json` | TEXT | 是 | — | 诊断关联 | Trace身份、父Span、Attempt Span、head-sampling决定；没有输出事件序列 |
| `extension_json` | TEXT | 否 | — | 扩展 | 固定请求字段之外的正式插件扩展；不保存正文或SSE |
| `usage_json` | TEXT | 否 | — | 事实 | 服务器/Executor报告的token usage映射；每请求数值独立 |

SQL外键：`profile_id` → `request_profiles.id`。

### 6.18 `request_profiles` — 无正文实际画像

- 生产/消费：Executor；分组、条件与请求详情。
- 基数与生命周期：完整画像相同才共享，高基数时可近每请求一行。
- 指标模式审阅：保留分组结果与最小生效条件，不必保留所有请求画像明细。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `id` | INTEGER | 自动分配 | PK1 | 关联 | 整数内部主键；不生成请求UUID |
| `digest` | BLOB | 否 | — | 共享 | 完整规范payload的SHA-256二进制摘要；只定位候选，不代表内容相等 |
| `payload` | TEXT | 否 | — | 共享 | 完整规范编码内容；按各字典的专门结构解释 |

索引/唯一约束：`request_profiles_digest` (digest)。

### 6.19 `attempt_plans` — 尝试控制计划

- 生产/消费：Scheduler/Executor；解释取消/场景判定。
- 基数与生命周期：相同计划共用；默认计划在fixture中只有1份。
- 指标模式审阅：普通汇总不需要；需要精确取消/SLO证据时保留对应结果或最小计划。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `id` | INTEGER | 自动分配 | PK1 | 关联 | 整数内部主键；不生成请求UUID |
| `digest` | BLOB | 否 | — | 共享 | 完整规范payload的SHA-256二进制摘要；只定位候选，不代表内容相等 |
| `payload` | TEXT | 否 | — | 共享 | 完整规范编码内容；按各字典的专门结构解释 |

索引/唯一约束：`attempt_plans_digest` (digest)。

### 6.20 `error_definitions` — 错误文本字典

- 生产/消费：Engine/Executor；实体故障详情。
- 基数与生命周期：相同错误文本共用；独特错误会增长。
- 指标模式审阅：按错误类别汇总可以更小，但会失去逐请求原始错误描述。

| 字段 | SQLite类型 | DDL可NULL | PK/默认值 | 数据类别 | 具体内容/用途 |
|---|---|---|---|---|---|
| `id` | INTEGER | 自动分配 | PK1 | 关联 | 整数内部主键；不生成请求UUID |
| `digest` | BLOB | 否 | — | 共享 | 完整规范payload的SHA-256二进制摘要；只定位候选，不代表内容相等 |
| `payload` | TEXT | 否 | — | 共享 | 完整规范编码内容；按各字典的专门结构解释 |

索引/唯一约束：`error_definitions_digest` (digest)。

## 7. JSON/紧凑字段实际结构

### 7.1 `sessions.metrics_json` 与 `attempts.metrics_json`

```text
[metric_definition_id, [各指标按共享定义顺序排列的值]]
```

请求/会话集合定义的payload为数组，每个指标定义依次包含：

```text
[name, unit, source, formula_version, [statistic_names...], availability, unavailable_reason]
```

单统计值保存标量；多统计值保存数组；全NULL可紧凑保存null但恢复统计字段结构。
同名指标不自动等价，单位、来源、公式、可用性/原因与统计结构都在内容比较中。
本fixture的Session指标是`session_duration`与`session_turns`；不是把整个Session塞进metrics字段。

临时fixture首条记录实际保存为：

```json
[3,[200.0,1]]
```

这里3是共享定义ID，两个值是200 ms与1个Turn。首条Attempt实际保存为：

```json
[4,[20.0,0.2,8,4,1.0,160.0,0.0,0.0,200.0,50.0,0.05]]
```

这些数的指标名与单位由定义4恢复，不能在没有对应定义时把它们当成统一单位的数组。

### 7.2 `turns.metrics_json`

```text
[metric_definition_id, [[目标定义中的位置, 保存的值], ...], [基值中明确删除的指标位置...]]
```

有`final_attempt_id`时，从对应Attempt保存的指标基值恢复未改变的值，再应用显式变更/删除。
没有基值时，所有值都独立保存。Reader只恢复保存的数据，不计算TTFT/ITL等公式。
`final_attempt_id`因此是**写入时选定的指标基值**；即使该字段为NULL，实际Attempt仍可存在于attempts表。

临时fixture首条Turn实际保存为`[2,[[11,null]],[]]`，其余未修改指标从最终Attempt基值恢复；这不表示该Turn只保存了一个NULL指标。

### 7.3 低频指标定义

`metric_points/grouped_metrics`同样引用metric_definitions，但payload为带kind的对象：

```json
{"kind":"point","metric":"ttft","unit":"ms","formula_version":"standard-window-v8","source":"runtime","statistics":["value"]}
```

上例是结构示意，不表示所有ttft行都用ms或runtime；实际单位/来源按Metrics输出保存。
组定义使用`kind=group`及实际统计字段名。点数值保存于`value`，组数值保存于`statistics_json`。
实体集合定义与汇总定义共用一张字典，Reader按各自编码恢复，不混算。

### 7.4 请求画像、计划、usage与Trace

`request_profiles.payload`固定RequestProfile字段：

| 字段 | 含义 |
|---|---|
| input_items / message_count / history_message_count / tool_count | 输入、消息、历史、工具数量；未知为NULL |
| text_chars / system_chars / developer_chars | 对应文本字符长度，不保存文本本身 |
| system_tokens_estimate / developer_tokens_estimate | 本地估计，不是服务器实测 |
| tokenizer_fingerprint | 估计所用tokenizer身份 |
| body_bytes | 实际准备正文长度，不保存正文 |
| model / stream | 模型身份与生效流式开关 |
| temperature / top_p / max_tokens | 生效生成参数画像 |
| context_mode / cache_isolation | 上下文及缓存隔离画像 |

相同完整画像只存一次，不同画像不合并。未知字段目前也作为null键进入JSON；示例画像约395 B，但本fixture仅一份，不是每请求395 B。

`attempt_plans.payload`固定字段：`after_outputs`、`after_first_output_ms`、`action`、`expected_status`、`expected_http_status`。
它描述取消/故障注入的触发与期望，不是通用HTTP请求参数副本。

`request_facts.usage_json`保存Executor实际usage映射，例如prompt_tokens/completion_tokens/total_tokens及缓存/协议扩展。
不能只凭字段名断言所有协议都有这些键；未知和缺失应保留，不伪造成0。

`request_facts.trace_json`固定TraceContext字段：`trace_id`、`parent_span_id`、`span_id`、`sampled`。
没有`output_timestamps_ns`或输出事件列表。实际样本在独立诊断消息/后端，不再从SQLite恢复。

### 7.5 低频/开放容器

| 字段 | 当前含义与已知结构 |
|---|---|
| runs.counts_json | Host维护的Run级计数结构；不是请求对象数组 |
| trials.parameters_json | Scheduler Trial参数及最终生效request_parameters |
| trials.metadata_json | 调度/准备/比较等Trial metadata；插件可扩展 |
| trial_facts.load_profile_json | LoadProfile：mode、目标并发/Session/请求速率、并发边界、arrival_distribution/gamma/ramp参数 |
| trial_facts.resource_limits_json | ready_capacity、max_pending_sessions、max_pending_requests |
| trial_facts.scheduling_json | offered/admitted/completed sessions/attempts、offering边界、drain、需求耗尽、终止原因、graph_coverage |
| trial_facts.validity_requirements_json | window、min_samples、min_duration_s、max_scheduler_lag_ms、load_tolerance_ratio |
| trial_facts.validity_json | trial_id、execution_status、status、reasons、observations |
| sweeps.payload_json | axis/phase/status/value、trial_ids、SLO checks、上下边界、reason、definition、validity；并非逐请求通知 |
| sessions.metadata_json / turns.metadata_json | 来源ID/顺序、execution_fingerprint、数据集策略等及第三方扩展；不同生产者可不同 |
| sessions.measurements_json | 抽出固定ns列后的扩展；标准结果常留下lifecycle空对象 |
| turns.measurements_json | `[request是否存在, 剩余测量对象]`；标准固定等待时间已进入类型化列 |
| request_facts.extension_json | 固定请求字段、profile、Trace之外的测量扩展 |
| measurements.value_json | 按name分域：evidence为配置/来源/条件证据；lifecycle为低频边界；stages为阶段时间；diagnostics为Metrics诊断；observation为配置/ClockAnchor；observation_summary为一次收尾覆盖/丢弃摘要 |
| grouped_metrics.dimensions_json | 分组维度键值数组 |
| grouped_metrics.statistics_json | 统计项→Metrics数值映射 |
| grouped_metrics.unavailable_reasons_json | 原因→样本数量映射 |
| error_definitions.payload | 完整错误描述的规范JSON字符串，非错误类别汇总 |

开放metadata/extension目前以“保留插件正式结果含义”为约束，不能仅因页面没展示就删除；但这也说明当前持久化契约范围比“仅标准指标”大。

## 8. 索引清单、成本与用途

30个索引均列出，包含SQLite自动创建的UNIQUE/非INTEGER主键索引。INTEGER主键对应rowid，不再自动创建一份同列索引。
rev索引用于当前结果补读；定义摘要索引用于精确内容候选查找；其余用于身份/父关联/排序和唯一性。

| 索引 | 表 / 列 | 唯一 | 百万fixture MB | 用途 |
|---|---|---|---:|---|
| `attempt_plans_digest` | `attempt_plans` (digest) | 否 | 0.0082 | 共享定义摘要定位候选，命中后比较完整payload |
| `attempts_revision` | `attempts` (revision) | 否 | 12.7631 | 当前结果按revision有序补读 |
| `error_definitions_digest` | `error_definitions` (digest) | 否 | 0.0082 | 共享定义摘要定位候选，命中后比较完整payload |
| `grouped_metrics_revision` | `grouped_metrics` (revision) | 否 | 0.0082 | 当前结果按revision有序补读 |
| `measurements_revision` | `measurements` (revision) | 否 | 0.0082 | 当前结果按revision有序补读 |
| `metric_definitions_digest` | `metric_definitions` (digest) | 否 | 0.0082 | 共享定义摘要定位候选，命中后比较完整payload |
| `metric_points_revision` | `metric_points` (revision) | 否 | 0.0492 | 当前结果按revision有序补读 |
| `metric_windows_revision` | `metric_windows` (revision) | 否 | 0.0082 | 当前结果按revision有序补读 |
| `request_profiles_digest` | `request_profiles` (digest) | 否 | 0.0082 | 共享定义摘要定位候选，命中后比较完整payload |
| `runs_revision` | `runs` (revision) | 否 | 0.0082 | 当前结果按revision有序补读 |
| `sessions_revision` | `sessions` (revision) | 否 | 19.4314 | 当前结果按revision有序补读 |
| `sessions_trial_order` | `sessions` (trial_id, ordinal) | 否 | 20.5783 | Trial内Session排序/分页 |
| `sqlite_autoindex_attempts_1` | `attempts` (turn_key, attempt) | 是 | 14.8111 | 主键或公开身份/组合身份唯一性；不是指标值 |
| `sqlite_autoindex_grouped_metrics_1` | `grouped_metrics` (run_id, trial_id, window, dimensions_json, metric) | 是 | 0.0082 | 主键或公开身份/组合身份唯一性；不是指标值 |
| `sqlite_autoindex_measurements_1` | `measurements` (run_id, scope, scope_id, name) | 是 | 0.0082 | 主键或公开身份/组合身份唯一性；不是指标值 |
| `sqlite_autoindex_metric_points_1` | `metric_points` (run_id, scope, scope_id, window, metric, statistic) | 是 | 0.2458 | 主键或公开身份/组合身份唯一性；不是指标值 |
| `sqlite_autoindex_metric_windows_1` | `metric_windows` (run_id, scope, scope_id, window) | 是 | 0.0082 | 主键或公开身份/组合身份唯一性；不是指标值 |
| `sqlite_autoindex_runs_1` | `runs` (run_id) | 是 | 0.0082 | 主键或公开身份/组合身份唯一性；不是指标值 |
| `sqlite_autoindex_sessions_1` | `sessions` (session_id) | 是 | 31.7686 | 主键或公开身份/组合身份唯一性；不是指标值 |
| `sqlite_autoindex_sweeps_1` | `sweeps` (run_id, sequence) | 是 | 0.0082 | 主键或公开身份/组合身份唯一性；不是指标值 |
| `sqlite_autoindex_trial_facts_1` | `trial_facts` (trial_id) | 是 | 0.0082 | 主键或公开身份/组合身份唯一性；不是指标值 |
| `sqlite_autoindex_trials_1` | `trials` (trial_id) | 是 | 0.0082 | 主键或公开身份/组合身份唯一性；不是指标值 |
| `sqlite_autoindex_turn_keys_1` | `turn_keys` (turn_id) | 是 | 30.6872 | 主键或公开身份/组合身份唯一性；不是指标值 |
| `sweeps_revision` | `sweeps` (revision) | 否 | 0.0082 | 当前结果按revision有序补读 |
| `trial_facts_comparison` | `trial_facts` (comparison_group_id, comparison_axis_name) | 否 | 0.0082 | 比较组/比较轴查询 |
| `trial_facts_revision` | `trial_facts` (revision) | 否 | 0.0082 | 当前结果按revision有序补读 |
| `trials_revision` | `trials` (revision) | 否 | 0.0082 | 当前结果按revision有序补读 |
| `trials_run_order` | `trials` (run_id, ordinal) | 否 | 0.0082 | Run内Trial顺序 |
| `turn_keys_session` | `turn_keys` (session_key, id) | 否 | 18.1944 | Session→Turn父关联/排序 |
| `turns_revision` | `turns` (revision) | 否 | 12.7631 | 当前结果按revision有序补读 |

这些索引不是“压测必须保存的指标”，而是当前完整结果/分页/补读契约的存储成本。
如果取消这些能力，应同步删查询路径和索引；保留明细时不能只删唯一性约束或让查询退化而仍宣称语义不变。

## 9. 写入和完整性规则

- 单writer，同一事务写定义、事实、实体与revision；提交之后才通知Observer。队列8192、100条/批、100ms保持现状。
- 表里只保存当前实体结果，Session启动更新终态；没有永久对象变更历史。
- 相同内容重复提交不推进revision；不同终态冲突失败并回滚。
- `turns`/`attempts`更新有不可变触发器；`sessions`已终态不可再改写。不存在通知触发器。
- 公共字典digest不是唯一约束：哈希相同还要逐内容比较，不能哈希碰撞合并。
- `metrics_json`里的引用没有SQL FK；writer同事务解析定义，Reader严格恢复缺失引用，不用fallback伪造值。
- 取消保留已执行/实际产生的结果；`turn_keys`不是将未执行Turn落盘为失败的通道。
- `read_updates`返回变化实体的当前状态，按revision/kind/internal key补读，不重放被覆盖的中间状态。
- 在最终文件之外还有运行中WAL/SHM、Metrics临时聚合和诊断后端。它们不包含在上面的867.79 MB最终文件里。
  当前百万测试SQLite/WAL/SHM采样峰值870.11 MB，Metrics临时目录峰值1350.60 MB，完成后临时目录已删除。

## 10. 审阅时应决定的保留边界

这是范围核对表，不是已经实施的另一种存储模式。

| 项目 | 当前做法 | 仅汇总指标所需 | 全量请求级指标所需 |
|---|---|---|---|
| Run/Trial条件、来源、资格、单位/公式 | 保存 | 保留 | 保留 |
| 正式聚合、分组、趋势 | 保存 | 保留 | 保留 |
| 每Turn/Attempt/Session的指标数值 | 全保存 | 可在精确聚合结束后不永久保存 | 保留确实需要的粒度 |
| 逐请求原始计时/usage完整对象 | 保存 | 不需要永久保存 | 仅需数值时也不必全保留；审计需要则另立明确范围 |
| 会话完整生命周期、文本时间、等待事实 | 保存 | 保存正式聚合及资格足够 | 是否保留逐会话/取消等待分析应单独决定 |
| 所有来源/插件metadata | 保存 | 留条件/分组所需定义即可 | 指标关联所需最小定位＋明确要求的插件结果 |
| 所有画像/执行计划/错误描述 | 保存完整含义并去重 | 对应条件/错误类别/取消结果汇总 | 按请求诊断需求取舍，不自动要求全对象 |
| 运行中逐请求SQLite补读 | 全量补读 | Observer可消费最新状态快照＋已提交正式汇总 | 可补读窄指标行；不必恢复完整领域结果 |
| 静态HTML | 汇总与趋势 | 保持 | 保持；明细服务按需读取 |

**建议优先收敛“永久结果集合”，再选物理表。** 如果真正需求是性能比较及报告，完整审计事实不应自动成为默认永久结果。
若需要逐请求指标，建立最小指标结果及独立可选诊断边界，不能用“所有原始事实都必须留”为默认理由。
精确计算仍在Metrics完成；减少永久保存不等于采用近似统计，也不等于压测期间丢弃核心计算事实。
这会改变此前“全部请求/Attempt完整事实永久保存”的需求，需要按你审阅的最终保留范围统一修改契约、Reader、Observation及报告，不能只删库表。

## 11. 可核对来源与验证

- 主schema及约束：[schema.py](../perf_benchmark/plugins/saver/sqlite/schema.py)
- 请求/实体物理布局：[layout.py](../perf_benchmark/plugins/saver/sqlite/layout.py)
- 写入与关联恢复：[entities.py](../perf_benchmark/plugins/saver/sqlite/entities.py)
- 指标紧凑编码：[metric_codec.py](../perf_benchmark/plugins/saver/sqlite/metric_codec.py)
- 汇总定义共享：[summaries.py](../perf_benchmark/plugins/saver/sqlite/summaries.py)
- 原始公开结果契约：[results.py](../perf_benchmark/pipeline/contracts/results.py)
- Metrics组装结果：[metrics.py](../perf_benchmark/pipeline/results/metrics.py)
- 当前验收：[schema19报告](result-process-separation-2026-09-30.md)、[原始档案](../benchmarks/reports/result-process-separation-2026-09-30.json.gz)
- 旧空间表：[schema18报告](result-storage-normalization-2026-09-29.md)、[原始档案](../benchmarks/reports/result-storage-normalization-2026-09-29.json.gz)

本文件通过内存SQLite展开实际最终DDL，再以`PRAGMA table_info/foreign_key_list/index_list/index_info`逐项检查；不是只抄源码里未展开的模板。
1000请求审查fixture用于读取存储格式/字段长度；没有修改生产代码，没有执行新的百万性能测试。

## 附录A：当前完整表DDL

以下为schema19创建后的实际20个CREATE TABLE，已经展开类型化测量列与revision，不是migration脚本。
初始化数据：artifact_meta `(19, standard-window-v8)`；result_identity创建一次数据库ID并保存observation-v2；result_state `(1,0)`。

### `artifact_meta`

```sql
CREATE TABLE artifact_meta(
  schema_version INTEGER NOT NULL,
  measurement_contract TEXT NOT NULL
);
```

### `result_identity`

```sql
CREATE TABLE result_identity(database_id TEXT NOT NULL, observation_contract TEXT NOT NULL);
```

### `result_state`

```sql
CREATE TABLE result_state(id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL);
```

### `runs`

```sql
CREATE TABLE runs(
  run_id TEXT PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL,
  created_at TEXT NOT NULL, preparing_at TEXT, started_at TEXT,
  finished_at TEXT, error TEXT,
  counts_json TEXT NOT NULL
, revision INTEGER NOT NULL DEFAULT 0);
```

### `trials`

```sql
CREATE TABLE trials(
  trial_id TEXT PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id),
  name TEXT NOT NULL, ordinal INTEGER NOT NULL, status TEXT NOT NULL,
  parameters_json TEXT NOT NULL, metadata_json TEXT NOT NULL, started_at TEXT,
  finished_at TEXT, error TEXT, session_count INTEGER NOT NULL,
  turn_count INTEGER NOT NULL, succeeded_turns INTEGER NOT NULL,
  failed_or_cancelled_turns INTEGER NOT NULL
, revision INTEGER NOT NULL DEFAULT 0);
```

### `trial_facts`

```sql
CREATE TABLE trial_facts(
  trial_id TEXT PRIMARY KEY REFERENCES trials(trial_id),
  load_profile_json TEXT NOT NULL, resource_limits_json TEXT NOT NULL,
  comparison_group_id TEXT, comparison_axis_name TEXT,
  comparison_axis_value_json TEXT, comparison_axis_unit TEXT,
  repetition_index INTEGER NOT NULL, expected_repetitions INTEGER NOT NULL,
  scheduling_json TEXT NOT NULL, validity_requirements_json TEXT, validity_json TEXT, execution_status TEXT NOT NULL
, revision INTEGER NOT NULL DEFAULT 0);
```

### `sweeps`

```sql
CREATE TABLE sweeps(
  run_id TEXT NOT NULL REFERENCES runs(run_id), sequence INTEGER NOT NULL,
  payload_json TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(run_id, sequence)
);
```

### `metric_windows`

```sql
CREATE TABLE metric_windows(
  run_id TEXT NOT NULL REFERENCES runs(run_id), scope TEXT NOT NULL,
  scope_id TEXT NOT NULL, window TEXT NOT NULL, start_ns INTEGER, end_ns INTEGER,
  duration_s REAL, availability TEXT NOT NULL, unavailable_reason TEXT, revision INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(run_id, scope, scope_id, window)
);
```

### `metric_points`

```sql
CREATE TABLE metric_points(
  run_id TEXT NOT NULL REFERENCES runs(run_id), scope TEXT NOT NULL,
  scope_id TEXT NOT NULL, window TEXT NOT NULL, metric TEXT NOT NULL,
  statistic TEXT NOT NULL, value REAL, availability TEXT NOT NULL,
  unavailable_reason TEXT, valid_sample_count INTEGER,
  expected_sample_count INTEGER, missing_sample_count INTEGER,
  definition_id INTEGER NOT NULL REFERENCES metric_definitions(id), revision INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(run_id, scope, scope_id, window, metric, statistic)
);
```

### `grouped_metrics`

```sql
CREATE TABLE grouped_metrics(
  run_id TEXT NOT NULL REFERENCES runs(run_id),
  trial_id TEXT NOT NULL REFERENCES trials(trial_id), window TEXT NOT NULL,
  dimensions_json TEXT NOT NULL, metric TEXT NOT NULL, sample_count INTEGER NOT NULL,
  eligible_sample_count INTEGER NOT NULL, valid_sample_count INTEGER NOT NULL,
  statistics_json TEXT NOT NULL, unavailable_reasons_json TEXT NOT NULL,
  definition_id INTEGER NOT NULL REFERENCES metric_definitions(id), revision INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(run_id, trial_id, window, dimensions_json, metric)
);
```

### `metric_definitions`

```sql
CREATE TABLE metric_definitions(id INTEGER PRIMARY KEY, digest BLOB NOT NULL, payload TEXT NOT NULL);
```

### `measurements`

```sql
CREATE TABLE measurements(
  run_id TEXT NOT NULL REFERENCES runs(run_id), scope TEXT NOT NULL,
  scope_id TEXT NOT NULL, name TEXT NOT NULL, value_json TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(run_id, scope, scope_id, name)
);
```

### `sessions`

```sql
CREATE TABLE sessions(
 id INTEGER PRIMARY KEY, session_id TEXT NOT NULL UNIQUE,
 trial_id TEXT NOT NULL REFERENCES trials(trial_id), ordinal INTEGER NOT NULL,
 status TEXT NOT NULL, started_at TEXT, finished_at TEXT,
 error_id INTEGER REFERENCES error_definitions(id), metadata_json TEXT NOT NULL,
 measurements_json TEXT NOT NULL, metrics_json TEXT NOT NULL, turn_count INTEGER NOT NULL, measure_mask INTEGER NOT NULL, m_lifecycle_started_ns INTEGER, m_lifecycle_completed_ns INTEGER, m_target_ns INTEGER, m_offered_ns INTEGER, m_admitted_ns INTEGER
, revision INTEGER NOT NULL DEFAULT 0);
```

### `turn_keys`

```sql
CREATE TABLE turn_keys(
 id INTEGER PRIMARY KEY, turn_id TEXT NOT NULL UNIQUE,
 session_key INTEGER NOT NULL REFERENCES sessions(id)
);
```

### `turns`

```sql
CREATE TABLE turns(
 id INTEGER PRIMARY KEY REFERENCES turn_keys(id), ordinal INTEGER NOT NULL,
 status TEXT NOT NULL, started_at TEXT, finished_at TEXT,
 error_id INTEGER REFERENCES error_definitions(id), estimated_input_tokens INTEGER,
 reference_output_tokens INTEGER, requested_output_tokens INTEGER,
 fact_id INTEGER REFERENCES request_facts(id), final_attempt_id INTEGER REFERENCES attempts(id),
 measurements_json TEXT NOT NULL, metrics_json TEXT NOT NULL,
 metadata_json TEXT NOT NULL, scenario_passed INTEGER,
 start_ns INTEGER, end_ns INTEGER, measure_mask INTEGER NOT NULL, m_lifecycle_started_ns INTEGER, m_lifecycle_completed_ns INTEGER, m_total_started_ns INTEGER, m_eligibility_started_ns INTEGER, m_eligibility_finished_ns INTEGER, m_eligibility_target_ns INTEGER, m_dependency_ready_ns INTEGER
, revision INTEGER NOT NULL DEFAULT 0);
```

### `attempts`

```sql
CREATE TABLE attempts(
 id INTEGER PRIMARY KEY, turn_key INTEGER NOT NULL REFERENCES turn_keys(id),
 attempt INTEGER NOT NULL, status TEXT NOT NULL,
 error_id INTEGER REFERENCES error_definitions(id), error_origin TEXT,
 fact_id INTEGER NOT NULL REFERENCES request_facts(id), metrics_json TEXT NOT NULL,
 scenario_passed INTEGER, trigger_ns INTEGER, decision_ns INTEGER, applied_ns INTEGER,
 plan_id INTEGER NOT NULL REFERENCES attempt_plans(id), revision INTEGER NOT NULL DEFAULT 0,
 UNIQUE(turn_key,attempt)
);
```

### `request_facts`

```sql
CREATE TABLE request_facts(
 id INTEGER PRIMARY KEY, present INTEGER NOT NULL,
 attempts INTEGER,
 response_mode TEXT,
 target_ns INTEGER,
 offered_ns INTEGER,
 admitted_ns INTEGER,
 started_ns INTEGER,
 first_output_ns INTEGER,
 last_output_ns INTEGER,
 response_completed_ns INTEGER,
 http_status INTEGER,
 output_event_count INTEGER,
 output_chars INTEGER,
 finish_reason TEXT,
 output_kind TEXT,
 result_ready_ns INTEGER,
 profile_id INTEGER REFERENCES request_profiles(id), trace_json TEXT,
 extension_json TEXT NOT NULL, usage_json TEXT NOT NULL
);
```

### `request_profiles`

```sql
CREATE TABLE request_profiles(id INTEGER PRIMARY KEY, digest BLOB NOT NULL, payload TEXT NOT NULL);
```

### `attempt_plans`

```sql
CREATE TABLE attempt_plans(id INTEGER PRIMARY KEY, digest BLOB NOT NULL, payload TEXT NOT NULL);
```

### `error_definitions`

```sql
CREATE TABLE error_definitions(id INTEGER PRIMARY KEY, digest BLOB NOT NULL, payload TEXT NOT NULL);
```

## 附录B：所有显式索引DDL

自动索引在第8节已完整列出，由表中PRIMARY KEY/UNIQUE生成，不存在另外的手写CREATE语句。

```sql
CREATE INDEX attempt_plans_digest ON attempt_plans(digest);
CREATE INDEX attempts_revision ON attempts(revision);
CREATE INDEX error_definitions_digest ON error_definitions(digest);
CREATE INDEX grouped_metrics_revision ON grouped_metrics(revision);
CREATE INDEX measurements_revision ON measurements(revision);
CREATE INDEX metric_definitions_digest ON metric_definitions(digest);
CREATE INDEX metric_points_revision ON metric_points(revision);
CREATE INDEX metric_windows_revision ON metric_windows(revision);
CREATE INDEX request_profiles_digest ON request_profiles(digest);
CREATE INDEX runs_revision ON runs(revision);
CREATE INDEX sessions_revision ON sessions(revision);
CREATE INDEX sessions_trial_order ON sessions(trial_id,ordinal);
CREATE INDEX sweeps_revision ON sweeps(revision);
CREATE INDEX trial_facts_comparison
  ON trial_facts(comparison_group_id, comparison_axis_name);
CREATE INDEX trial_facts_revision ON trial_facts(revision);
CREATE INDEX trials_revision ON trials(revision);
CREATE INDEX trials_run_order ON trials(run_id,ordinal);
CREATE INDEX turn_keys_session ON turn_keys(session_key,id);
CREATE INDEX turns_revision ON turns(revision);
```

## 附录C：3个不可变约束触发器

下列触发器不生成通知记录，也不二次写revision。

### `attempts_immutable`

```sql
CREATE TRIGGER attempts_immutable BEFORE UPDATE ON attempts WHEN (OLD.id IS NOT NEW.id OR OLD.turn_key IS NOT NEW.turn_key OR OLD.attempt IS NOT NEW.attempt OR OLD.status IS NOT NEW.status OR OLD.error_id IS NOT NEW.error_id OR OLD.error_origin IS NOT NEW.error_origin OR OLD.fact_id IS NOT NEW.fact_id OR OLD.metrics_json IS NOT NEW.metrics_json OR OLD.scenario_passed IS NOT NEW.scenario_passed OR OLD.trigger_ns IS NOT NEW.trigger_ns OR OLD.decision_ns IS NOT NEW.decision_ns OR OLD.applied_ns IS NOT NEW.applied_ns OR OLD.plan_id IS NOT NEW.plan_id) BEGIN SELECT RAISE(ABORT,'conflicting terminal result'); END;
```

### `sessions_immutable`

```sql
CREATE TRIGGER sessions_immutable BEFORE UPDATE ON sessions WHEN OLD.status IN ('succeeded','failed','cancelled') AND (OLD.id IS NOT NEW.id OR OLD.session_id IS NOT NEW.session_id OR OLD.trial_id IS NOT NEW.trial_id OR OLD.ordinal IS NOT NEW.ordinal OR OLD.status IS NOT NEW.status OR OLD.started_at IS NOT NEW.started_at OR OLD.finished_at IS NOT NEW.finished_at OR OLD.error_id IS NOT NEW.error_id OR OLD.metadata_json IS NOT NEW.metadata_json OR OLD.measurements_json IS NOT NEW.measurements_json OR OLD.metrics_json IS NOT NEW.metrics_json OR OLD.turn_count IS NOT NEW.turn_count OR OLD.measure_mask IS NOT NEW.measure_mask OR OLD.m_lifecycle_started_ns IS NOT NEW.m_lifecycle_started_ns OR OLD.m_lifecycle_completed_ns IS NOT NEW.m_lifecycle_completed_ns OR OLD.m_target_ns IS NOT NEW.m_target_ns OR OLD.m_offered_ns IS NOT NEW.m_offered_ns OR OLD.m_admitted_ns IS NOT NEW.m_admitted_ns) BEGIN SELECT RAISE(ABORT,'conflicting terminal result'); END;
```

### `turns_immutable`

```sql
CREATE TRIGGER turns_immutable BEFORE UPDATE ON turns WHEN (OLD.id IS NOT NEW.id OR OLD.ordinal IS NOT NEW.ordinal OR OLD.status IS NOT NEW.status OR OLD.started_at IS NOT NEW.started_at OR OLD.finished_at IS NOT NEW.finished_at OR OLD.error_id IS NOT NEW.error_id OR OLD.estimated_input_tokens IS NOT NEW.estimated_input_tokens OR OLD.reference_output_tokens IS NOT NEW.reference_output_tokens OR OLD.requested_output_tokens IS NOT NEW.requested_output_tokens OR OLD.fact_id IS NOT NEW.fact_id OR OLD.final_attempt_id IS NOT NEW.final_attempt_id OR OLD.measurements_json IS NOT NEW.measurements_json OR OLD.metrics_json IS NOT NEW.metrics_json OR OLD.metadata_json IS NOT NEW.metadata_json OR OLD.scenario_passed IS NOT NEW.scenario_passed OR OLD.start_ns IS NOT NEW.start_ns OR OLD.end_ns IS NOT NEW.end_ns OR OLD.measure_mask IS NOT NEW.measure_mask OR OLD.m_lifecycle_started_ns IS NOT NEW.m_lifecycle_started_ns OR OLD.m_lifecycle_completed_ns IS NOT NEW.m_lifecycle_completed_ns OR OLD.m_total_started_ns IS NOT NEW.m_total_started_ns OR OLD.m_eligibility_started_ns IS NOT NEW.m_eligibility_started_ns OR OLD.m_eligibility_finished_ns IS NOT NEW.m_eligibility_finished_ns OR OLD.m_eligibility_target_ns IS NOT NEW.m_eligibility_target_ns OR OLD.m_dependency_ready_ns IS NOT NEW.m_dependency_ready_ns) BEGIN SELECT RAISE(ABORT,'conflicting terminal result'); END;
```
