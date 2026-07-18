# Blueprint Conformance

审计基准是旧仓库中的四份设计文档，冲突时以
`implementation_blueprint.md` 为准。

## 当前结构

```text
config -> typed config and legacy translation
core -> immutable domain models and events
datasets -> streaming read/normalize/build/select
engine -> controller routes, scheduler and request execution
protocols -> protocol clients and shared HTTP transport
results -> formulas, SQLite facts, queries and renderers
application -> composition root, sweep, warmup and tuning use cases
```

原 `planning/` 已并入 `application/`。这是蓝图允许的拆分条件：原
`application.py` 已超过 300 行，且 sweep、warmup、controller composition
是可独立测试的 use case。没有保留旧路径转发层。

## 扩展规则

- 数据加工只使用 typed reader/normalizer/builder/transform。
- 选择与排序由磁盘型 `SamplingService` 分开表达。
- DatasetConfig 在运行前联合校验 ingest batch、prefetch 和两个同时
  build SQLite connection 的 cache 上限，它们的总和不能超过 memory budget。
- workload config 到 controller、controller 到 runner、protocol 到 client、
  tuning strategy 到 search policy 都使用分类显式 mapping。
- 内建 recipe、protocol、controller route、admission、context、think-time 和
  tuning mapping 使用只读 mapping proxy，运行时不能动态替换。
- Run manifest 记录冻结后的 protocol/controller/subscriber 顺序与版本、
  effective-config hash、运行环境和 phase 顺序；每个 Trial 独立持久化
  `selection_id + selected hash + rank range`。
- Trial 只创建一个 EventPublisher；`TrialStarted/PhaseChanged/TrialDraining/
  TrialCompleted/TrialFailed` 是 typed facts。WARMUP 不计量，STEADY 停止
  admission 后转入 DRAIN，已发请求的 drain terminal facts 仍进入指标与 SQLite。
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
  同步记录 queue high-water，并持久化到 Trial diagnostics。
- fixed-session、session-rate 和 legacy lanes 共用 session 创建、request
  scheduling 和 terminal transition；admission、ready queue、think-time 和 pacing
  仍是各 workload 的 typed policy，不复制状态转换主线。
- RequestRate 与 SessionRequestRate 在唯一 permit generator 处发布
  `PermitCreated/PermitUnmet`；duration 之外和 workload 已结束后不产生
  phantom permit，unmet reason 是稳定 typed fact。
- 不提供通用 mutable HookManager；事件只记录 immutable facts。
- SLA 与 ACC 共用一个 `TuningSearch` 状态机，只替换判定和区间候选函数。

## 代码量门禁

2026-07-18 当前手写 Python 物理行数：

| 范围 | 行数 | 上限 |
|---|---:|---:|
| production total | 10,122 | 12,000 |
| core + engine + application | 2,499 | 2,500 |
| datasets | 3,200 | 3,200 |
| protocols | 848 | 850 |
| config + new CLI | 797 | 800 |
| largest file | 600 | 600 |

门禁由 `tests/test_code_size_gates.py` 自动验证。新增功能不能通过移动到未统计
目录规避门禁；application 子模块已全部计入 core surface。

## 超长函数审查

蓝图允许超过 80 行时在 review 中说明。当前例外不是新增 plugin surface：

| 函数 | 行数 | 保留原因与后续边界 |
|---|---:|---|
| dataset pipeline `prepare` | 148 | 单一 atomic staging/commit/cleanup 异常边界；拆分不能分散清理责任 |
| fixed-session scheduler | 101 | 单一 session state owner；共用 terminal transition 已提取 |
| application prepared run | 128 | Run 事务边界；selection/sweep/complete/fail 必须保持同一 try/finally |
| result `_write_batch` | 96 | 单一 SQLite transaction 与 event projection 边界 |
| dataset builder `build` | 95 | 外部排序 cursor 和原子 prepared 写入边界 |
| result `finalize_trial` | 92 | 单一只读 snapshot 内计算并提交 summary |
| application `_run_trial` | 101 | Trial begin/warmup/steady/finalize/fail 生命周期边界 |
| sampling `apply` | 88 | selection DB 的原子创建、manifest 和失败清理边界 |

这些例外不能继续增长。新增分支优先进入已有 typed policy/mapping；当能够提取
无状态纯函数或 command handler 且不复制事务/状态所有权时再缩短。

## 已知架构债务

- `application` 仍直接组装具体 adapter，这是蓝图指定的唯一 composition root，
  不是 domain/engine 的反向依赖。
- Event payload 中的 `FirstOutputReceived`、`QueueSampled/ClientLagSampled`
  尚未从现有 result/diagnostics 上升为完整 typed facts。
- 第三方 entry-point plugin discovery 尚无真实仓库外需求，因此按 D16 不实现。
