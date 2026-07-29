# Blueprint Conformance

> 这是 2026-07-21 的阶段性快照。分类 Registry、ComponentGraph 和 binding manifest
> 引入后的当前状态以 `implementation_alignment_review.md` 和
> `implementation_blueprint.md` 的最新门禁为准。

审计基准是旧仓库中的四份设计文档，冲突时以
`implementation_blueprint.md` 为准。

## 当前结构

```text
config -> typed canonical config
core -> immutable domain models and events
datasets -> streaming read/normalize/build/select
engine -> controller routes, scheduler and request execution
protocols -> protocol clients and shared HTTP transport
results -> formulas, SQLite facts, queries and renderers
application -> composition root, sweep, warmup and tuning use cases
entrypoint/cli/dataset_stats/dataset_tools/orchestration/sync_cli -> presentation entry modules
```

原 `planning/` 已并入 `application/`。这是蓝图允许的拆分条件：原
`application.py` 已超过 300 行，且 sweep、warmup、controller composition
是可独立测试的 use case。没有保留旧路径转发层。
顶层辅助模块只负责命令入口、参数编排和展示，不形成第七个领域包；自动化边界测试
禁止 `application/core/datasets/engine/protocols/results` 反向 import 它们。

## 扩展规则

- 数据加工只使用 typed reader/adapter/transform/builder；校验和 profile 仍由 pipeline
  固定步骤负责，不伪装成通用 Hook。
- 选择与排序由磁盘型 `SamplingService` 分开表达。
- DatasetConfig 在运行前联合校验 ingest batch、prefetch 和两个同时
  build SQLite connection 的 cache 上限，它们的总和不能超过 memory budget。
- prepared cache 命中后由 loader 和 WorkloadCursor 双重只读打开；cache miss
  在创建 staging 前检查工作目录最低可用空间，磁盘不足不会留下半成品。
- workload config 到 controller、controller 到 runner、protocol 到 client、
  tuning strategy 到 search policy 都使用分类 Registry 或冻结 binding。
- 内建 dataset/protocol/controller/admission/context/think-time/tuning Plugin 由唯一
  bootstrap 注册并冻结，运行时不能动态替换；recipe 只作为 adapter 内部 mapper。
- Run manifest 记录冻结后的 protocol/controller/subscriber 顺序与版本、完整脱敏
  effective config 及 hash、target model、运行环境和 phase 顺序；API key、MySQL
  password 和全部自定义 header value 均不会落库。每个 Trial 独立持久化
  `selection_id + selected hash + rank range`。
- Run manifest 额外记录 machine/processor、wall/monotonic clock anchor，以及
  `active_sessions × per_session_context_bytes` 的 AppendActualOutput 运行前上界；
  该上界由冻结 workload mapping 计算，不允许运行中改变。
- Trial diagnostics 由 typed phase event 记录 WARMUP/STEADY/DRAIN 的实际首末
  monotonic offset；静态 manifest 保留冻结顺序，报告同时展示实际窗口。
- Trial 只创建一个 EventPublisher；`TrialStarted/PhaseChanged/TrialDraining/
  TrialCompleted/TrialFailed` 是 typed facts。WARMUP 不计量，STEADY 停止
  admission 后转入 DRAIN，已发请求的 drain terminal facts 仍进入指标与 SQLite。
- 所有 workload 共享 Run 前冻结的 `drain_timeout_s`。超时会发布 typed
  `TrialDrainTimedOut`、取消并收束在途 task、持久化 cancelled request terminal fact，
  并将 Trial 标记为 `drain_timeout`，不会静默截断或假装正常完成。
- scheduler 记录 `scheduled_offset_ns`，protocol client 以 Trial monotonic origin
  独立记录 started/first-output/completed；scheduled 不再由 started 回填。
- request header 与 per-request timeout 是两个 frozen typed middleware；encoder
  只生成 payload，transport 拒绝未经过 timeout middleware 的请求。middleware
  名称、版本、脱敏配置和顺序进入 Run manifest。
- EventPublisher 按序 await critical sinks；best-effort subscriber 只接受同步
  non-blocking `offer`，失败按固定 subscriber 名称聚合，不产生无界 task/error list。
  第一个 critical sink 是同步 `OnlineMetricsReducer`，它与 SQLite 共用
  versioned formulas，只保存固定 metric aggregates 和 active-session start offsets。
  SQLite subscriber 使用有界 backpressure，writer 失败会唤醒 producer，并将
  Trial 标记为 `incomplete_persistence`；critical sink 失败后 engine 停止
  admission，收束已创建的 in-flight task 后再退出。业务 event 入队时
  同步记录 queue high-water，并持久化到 Trial diagnostics。首输出回调立即冻结
  request、offset 和 phase，再异步发布 typed fact；request terminal 前会确认
  critical delivery，sink 失败不会被伪装成成功 terminal fact。
- fixed-session 和 session-rate 共用 session 创建、request
  scheduling 和 terminal transition；admission、ready queue、think-time 和 pacing
  仍是各 workload 的 typed policy，不复制状态转换主线。两条新 session 主线在
  policy/scheduler 读取状态快照时发布 `QueueSampled`，明确记录 pending、ready、
  active-session 和 in-flight 计数；request workloads 不伪造 session ready queue。
- `QueueSampled` 不只在 scheduler 测试中出现；online reducer 将 pending/ready/
  active/in-flight 四个队列计数压成固定聚合，并随 Trial diagnostics 报告，
  不保存无界 snapshot 列表。
- `append-actual-output` 的每会话 `max_bytes` 是 Run 前冻结的 typed 上界；
  fixed-session、session-rate 和 first-turn warmup 共用同一原子追加检查，
  不会让 active context 随数据集总 turn 数无界增长。
- Trial summary 明确持久化 `session_arrival_rate` 与 `session_success_rate`，不要求
  报告消费者从 session rows 猜测会话准入结果。
- Offered/Admitted/Rejected/Expired Logical Request、Attempt、Retry 与 Unmet Permit
  分别从 logical request、attempt、retry event 和 append-only `arrival_facts` 汇总，写入
  versioned metric points；控制台、导出和 MySQL projection 使用同一组值。
- Trial diagnostics/HTML 直接记录 `target_request_rate`、
  `admitted_logical_request_rate`、`attempt_send_rate`，并保留定义明确的
  `actual_request_rate` 兼容别名，以及
  `target_active_sessions`、时间加权 `actual_active_sessions`、`unmet_permits` 和
  `max_dispatch_lag_ms`，不要求报告消费者跨 config/summary 自行拼接调度结论。
  时间加权值由全部 typed session 生命周期总时长除以 Trial 计量窗口得到，不受
  `QueueSampled` 事件频率影响，也不保存无界采样序列。
- session error action 由共享 `SessionErrorAction` 枚举冻结；`EndSession`、
  有界 `RetryTurn`、`SkipTurn` 和 `AbortTrial` 进入 workload config/报告，
  并在三条 session controller 共用的 terminal transition 中执行。
- 到达类型、think-time 分布、READY 分派、conversation sampling、数据耗尽、
  cache、sampling、criteria、trial data 和 tuning strategy 统一使用 core 公开的
  稳定字符串枚举；Pydantic JSON 仍输出原协议值。session admission 的内部
  `READY/NEW` 使用非字符串 action，session ID 恰为 `"new"` 时不会与控制哨兵冲突。
  dataset recipe/context 和 synthetic distribution 在读取边界后也转换为 typed
  enum。AST 全局审计保留的裸字符串判断仅限 CLI/TOML、OpenAI/manifest schema、
  SQLite discriminator、文件格式和 parser event 等外部边界，不作为内部策略状态。
  `test_runtime_control_flow_does_not_use_string_policy_values` 持续禁止
  core/engine/application 重新引入字符串比较、match、三元或直接 return 的策略值。
- TTFT/E2E/TPOT/ITL/decode/session-duration 的持久化标识统一由公开
  `MetricName` 定义；公式、SQLite 聚合和报告使用同一契约，AST 门禁禁止主线重新
  散落同名字符串。旧报告 comparison alias 仍作为外部 schema 边界保留。
- 报告 source 使用 `ReportSource`，默认产物名和 report/MySQL post-process kind
  使用命名常量；AST 门禁保证 `sqlite`、`perf_report.html` 和 `report` 只保留一个
  生产定义。配置字段、OpenAI schema 和文件字段等不同语义的同名字面量不混为一类。
- RequestRate 与 SessionRequestRate 在唯一 permit generator 处发布
  `PermitCreated/PermitUnmet`；duration 之外和 workload 已结束后不产生
  phantom permit，unmet reason 是稳定 typed fact。RequestRate、HistoricalReplay
  和 SessionRequestRate 只在实际 dispatch 后发布 `ClientLagSampled`，target due
  与 actual dispatch lag 进入同一个不可变事实。
- retry 允许继续时，失败 Attempt 以 `logical_terminal=false` 发布并持久化，随后发布
  `RequestRetried`；只有最终 Attempt 或 admission terminal decision 产生一次 Logical
  Request 终态。session terminal event 在 request terminal fact 之后发布。
- 客户端热路径由旧版 `ModelBenchmark` 的 10/100 请求 fixture 固定行为基线；
  新版用相同 immediate fake request、16 并发和多轮中位数分别门禁 p95 dispatch
  与 process CPU/request。测试走生产默认 UUID 和 typed event 发布路径，不用
  fake clock 掩盖事件开销。
- `--debug` 只开启标准 logging adapter；dataset prepare/cache 和统一 typed event
  发布点记录安全关联字段，不序列化 event payload，因此 prompt、生成正文和 secret
  不会进入调试日志。默认级别下仅保留一次关闭的 debug call，由客户端开销门禁约束；
  入口还支持 `--log-file`、`--log-max-bytes` 和 `--log-backup-count`，并使用
  RotatingFileHandler 进行轮转。
- 控制台脚本由独立 `entrypoint` 先同步输出 logo，再进入 CLI 参数解析；程序化
  `cli.main([...])` 不输出横幅。entrypoint 被归类为 presentation module，领域包
  的反向 import 门禁同样覆盖它。
- `core` 只允许标准库和 core 内部 import；`core/engine` 自动拒绝
  aiohttp、SQLite、pandas 和 tqdm adapter。first-turn warmup 的 SQLite state store
  归属 results adapter，engine 只依赖 `FirstTurnStateSource` 端口。本地媒体文件读取
  归属 protocols adapter，额外 AST 门禁禁止 core 调用常见文件读写 API。
- `ReportQueryService` 的公开 query 同时保留 `attempt_id` 和 `phase`，支持按
  Trial + phase 流式读取；CSV/XLSX/HTML/对比布局由模块级 renderer 实现，CLI
  不再调用私有 query。AST 架构测试禁止 renderer 实现重新进入 query class；
  `ReportService` 仅作为公开兼容别名。HTML renderer 恢复旧版蓝色 header、环境信息、
  KPI 总览和可展开明细区，并单独展示 `EffectiveConfig.metadata` 中的模型服务、
  软件和硬件信息；分布仍使用有界 SQL histogram。
- `session_results` 物理持久化 `turns_started`；terminal projection 从 request facts
  按 session + `DISTINCT turn_id` 计算，同一 Turn 的 retry attempt 不会重复计数。
- 结果存储区分永久事实与过程数据：`request_results` 保留请求终态、时间、token 数和错误；一个请求的 ITL 以 `itl_ns_json` 列表保存，不再将每个 token 间隔展开成 `metric_samples` 行。绝对 token 时间点 `token_offsets_json` 只是过程数据，新写入始终为空列表；schema v8 会将旧数据迁移后清理它。`metric_samples` 只作为 trial 运行期间的派生计算缓存，`TrialProjection.project(...)` 在同一事务中写入带 `formula_version` 的 `metric_points`、持久化 diagnostics、清理过程 sample，并最后标记 Trial completed；不再写入 `summary_json` 兼容投影，报告和 MySQL outbox 都从事实/metric_points 查询模型生成。MySQL outbox 成功投递后只保留状态/尝试次数，清空重复 payload。
- MySQL 适配作为运行后 sink 写 canonical `benchmark_runs`/`benchmark_trials` 投影，主键统一为 `run_id`/`trial_id`；远端不再创建或读取旧的 case 表。
- 不提供通用 mutable HookManager；事件只记录 immutable facts。
- 容量搜索使用一个 `CapacitySearch` 状态机；`search_method` 只选择 `binary` 或 `interpolated` 候选算法，`sweep_guard` 与 `capacity` 是独立的 Trial 判定。

## 代码量门禁

2026-07-21 当前手写 Python AST 规范化逻辑行（空行和 formatter 换行不计）：

| 范围 | 行数 | 上限 |
|---|---:|---:|
| production total | 8,373 | 8,500 |
| core + engine + application | 2,102 | 2,105 |
| datasets | 2,150 | 2,150 |
| protocols | 645 | 645 |
| results | 1,185 | 1,200 |
| config + new CLI | 515 | 515 |
| largest file | 439 | 450 |

门禁由 `tests/test_code_size_gates.py` 自动验证，Ruff format/check 是同级必过项。新增功能不能通过删空行、压长行或移动到未统计目录规避门禁；application 子模块已全部计入 core surface。
metric summary 已从 SQLite store 归入 `results/models.py`，application 返回 DTO
归回唯一 composition root；没有在六个领域包之外创建额外事实层。控制器构造、请求
spec 和历史时间差的共同行为已去重。当前 datasets/protocols/config+CLI 已到上限，
core surface 只余 3 行、results 只余 15 行；继续新增生产逻辑前必须先删除重复或
收缩职责，不能提高门禁。

## 超长函数审查

蓝图允许超过 80 行时在 review 中说明。当前例外不是新增 plugin surface：

| 函数 | 行数 | 保留原因与后续边界 |
|---|---:|---|
| dataset pipeline `prepare` | 161 | 单一 atomic staging/commit/cleanup 异常边界；拆分不能分散清理责任 |
| fixed-session scheduler | 104 | 单一 session state owner；共用 terminal transition 已提取 |
| application prepared run | 162 | Run 事务边界；selection/sweep/complete/fail 必须保持同一 try/finally |
| result `_write_batch` | 96 | 单一 SQLite transaction 与 event projection 边界 |
| dataset builder `build` | 95 | 外部排序 cursor 和原子 prepared 写入边界 |
| result `TrialProjection.project` | 91 | 单一只读 snapshot 内计算并原子提交 summary |
| application `_run_trial` | 104 | Trial begin/warmup/steady/finalize/fail 生命周期边界 |
| sampling `apply` | 86 | selection DB 的原子创建、manifest 和失败清理边界 |

这些例外不能继续增长。新增分支优先进入已有 typed policy/mapping；当能够提取
无状态纯函数或 command handler 且不复制事务/状态所有权时再缩短。

## 已知架构债务

- `application` 仍直接组装具体 adapter，这是蓝图指定的唯一 composition root，
  不是 domain/engine 的反向依赖。
- 第三方 entry-point plugin discovery 尚无真实仓库外需求，因此按 D16 不实现。
