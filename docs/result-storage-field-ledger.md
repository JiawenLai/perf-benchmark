# Schema 19 结果与过程字段归属账本

基线：bddb53f4 / schema 17。保留全部已执行事实；本表描述物理归属；仅输出事件细节移出正式结果、增量接口改为当前结果补读。

| 字段组 | 生产者 | 消费者 | 唯一归属 / 处理 |
|---|---|---|---|
| Run/Trial 配置、来源、资格、窗口、计数 | Coordinator/Scheduler/Metrics | 比较、报告、Observer | 原有低频表保留 |
| Session 身份、顺序、状态、生命周期 | Engine | 层级查询、部分结果 | sessions；启动更新终态，不新增历史快照 |
| Turn 身份、顺序、生命周期、eligibility、来源 metadata | Engine/准备流程 | 排序、来源定位、下钻 | turns，独立于 Attempt |
| Attempt 编号、状态、scenario、error_origin、取消三个时间点 | Engine/Executor | 重试与取消核对、时间线 | attempts，所有实际尝试保留 |
| 请求时间点、response_mode、输出计数、finish_reason、usage、trace_context | Executor/Engine | 指标核对、下钻、Observer | request_facts，Turn 与最终 Attempt 内容相同才共享 |
| profile / plan | Executor/Scheduler | 条件、画像、取消解释 | request_profiles / attempt_plans，完整内容匹配 |
| metrics 集合结构、定义、统计字段名 | Metrics Plugin | Reader/Exporter | metric_definitions；数值保留紧凑编码，Reader 不运算公式 |
| Turn 与最终 Attempt 相同的指标 | Metrics Plugin | Reader | Attempt 基值与 Turn 显式差异，缺失项用删除标记 |
| error 文本 | 执行生命周期 | 故障解释 | error_definitions；每个实体保留自己的关联 |
| 任意 metadata、扩展 measurement/usage 字段 | Plugin/公共 Host | 扩展与离线比较 | 原样保留，不按当前 UI 使用情况删字段 |
| 采样输出时间戳 | Metrics Host | Observer/OTLP/Tempo 请求诊断 | 不属于 ResultRecord，不进入 Saver；完整指标计算后临时提取前512事件，32KiB非阻塞 datagram，关闭/拥塞时丢弃可见 |
| 提交修订号/当前行修订号 | Saver | ResultReader/Observer | 同事务保存，按(revision,kind,rowid)补读；相同内容不推进；无历史状态或通知日志 |
| 提交唤醒、消费游标、页面缓存 | Saver/Observer/应用 | 提前唤醒与展示 | 仅临时持有；通知可丢，周期补读当前SQLite结果可靠恢复 |
| CPU/RSS、队列、loop lag、GPU/服务样本、预览直方图 | 诊断采集 | Observation/诊断后端 | 最新内存快照或诊断后端；不逐点写SQLite，关闭时仅保存低频覆盖摘要，未返回计数为未知 |
| ready/连接/正文/清理/任务资源 | Scheduler/Engine/runtime | 当前执行 | 当前Run/请求/Session生命周期持有，终结立即释放，不保存到结果表 |
| 重复指标描述、空统计包装、重复请求副本 | 序列化 | 无独立语义 | 删除重复表示，公开读取逐值恢复 |
| 编码/字典缓存 | Saver | 当前批次 | 有界，事务失败清空，不持久化缓存 |
| Metrics DuckDB 中间事实与 ITL | Metrics Backend | 精确聚合 | 临时状态，按 Trial 生命周期释放并记录磁盘峰值 |
| 全量 HTML 请求副本 | Exporter | 原静态下钻 | 删除；正式汇总和趋势保留，明细走 Reader/API/TUI |

原始请求正文、响应正文和 SSE 已不属于结果持久化。本轮不把不存在的内容算作节省。

## 物理关联与恢复边界

```text
runs → trials → sessions → turn_keys → turns
                            └────────→ attempts (turn_key, attempt)
turns / attempts → request_facts → request_profiles
attempts → attempt_plans
turns / attempts / sessions → error_definitions
紧凑指标值 → metric_definitions
turns → 已存在最终 Attempt 的指标基值 + 显式差异
```

- `turn_keys` 仅表示身份，Reader 不将其视为已执行终态；Attempt 提前提交不会制造失败 Turn。
- Session 的 `started_at/finished_at` 与 lifecycle、Turn 的等待/资格时间点均独立保留。
  固定纳秒字段进入 nullable INTEGER，presence mask 区分“字段不存在”和“显式 null”；扩展映射继续规范 JSON。
- request_facts 的固定列为 attempts、response_mode、target/offered/admitted/started/first_output/last_output/
  response_completed/result_ready_ns、http_status、output_event_count、output_chars、finish_reason、output_kind。
  usage、Trace 和插件扩展分别保存，不删未被标准插件使用的键。
- Turn 的 `start_ns/end_ns` 是已有时间筛选所需的窄投影；Reader 不用这些列替代独立生命周期事实。
- 公共 ID 完整保留，关联使用 INTEGER；Attempt 仍以 Turn ID 和 attempt_no 恢复公开身份。
- 字典缓存最多4096项、4MiB；指标集合定义编码缓存最多128项、每项编码最多32768字节，均不随请求数无限增长。
- 相同终态重复提交不推进修订号，冲突回滚整个事务。Session 启动更新到终态后也不可再次改写。
- 如果最终 Attempt 尚未提交，Turn 保存独立完整指标；以后提交 Attempt 不追溯改写已经提交的 Turn 指标基值。
  公开请求事实中的 attempts 编号仍保留，Reader 不推测缺失 Attempt。

## 删除后的能力影响

正式请求状态、计时、精确指标和插件扩展仍逐值恢复。明确改变的能力是：

- 输出事件序列只存在于临时诊断通道与 Tempo；SQLite无法恢复，独立 observe仅补导概要。
- 增量接口读当前提交状态，不重演Session等实体的中间历史。
- 请求列表不恢复完整画像/计划/扩展；选择请求后通过详情接口恢复完整结果。

静态 HTML 不再携带全部请求明细；必须同时保留关联数据库，通过结果服务/TUI 分页读取。
指标统计、正式分组、资格、条件差异与趋势不受此展示变化影响。

## 生命周期、恢复及删除影响

| 类别 | 生命周期 | 恢复方式 | 删除/过期影响 |
|---|---|---|---|
| 实验条件、身份、独立生命周期、请求事实、精确指标/统计/插件扩展 | Run永久结果 | SQLite类型化关系与规范编码，Reader只连接和恢复 | 不删除；比较、资格、重试/取消核对保持原含义 |
| 画像、计划、错误、指标定义 | 首次出现至数据库删除 | 内容精确匹配的共享定义 | 不删除；哈希碰撞不能合并不同内容 |
| 请求正文/响应正文/live continuation | 准备或活动请求/Session期间 | 不从结果恢复 | 不影响已记录计时/usage/指标；不能事后重建正文 |
| DuckDB请求投影/完整ITL/occupancy | 对应精确聚合完成前 | 正式Metrics输出保存后释放 | 不支持Reader离线重算公式；正式统计保持精确 |
| 行修订号、提交水位 | 当前结果数据库期间 | 有界短事务补读当前状态，重启从零重建 | 不提供历史中间状态；修订号差不是请求数 |
| 采样输出事件 | 当前Metrics批次→临时IPC→诊断后端保留期 | 仅查询外部Tempo，按Trace/Attempt父子关系验证 | 缺失/过期/截断/不可达明确展示，不填造间隔 |
| 资源诊断与预览 | 最新快照/诊断后端保留期 | Observer快照及外部采集查询 | 不属于正式测量；覆盖、时间、新鲜度及丢弃可见 |
| HTML、UI分页缓存 | 派生展示产物/页面期间 | 正式汇总和趋势从Reader派生，明细按需查询 | HTML不包含全部请求或诊断副本 |

低频MetricPoint/GroupedMetric的单位、来源、公式与统计结构进入metric_definitions。
每条点/组保留其数值、可用性、原因及样本计数；没有运行公式或近似统计。
