# 调度模型

采样（选择哪些数据）与调度（什么时候发送）是两个独立层：

- `selection.selectors` 的有序 Plugin 链决定候选范围；
- `selection.orderer` 决定选择后的顺序；
- `workload.kind` 决定并发、请求率、时间回放或会话调度；
- request middleware 负责协议请求和响应解析，不直接修改调度状态。

## 两层执行 seam

Application 对每个 Trial 只调用一次：

```python
result = await phase_executor.execute(plan, selection)
```

`TrialPhaseExecutor.execute(...)` 统一拥有 request warmup、first-turn warmup、measured、feed、publisher、
事实摄取、projection 和 cleanup 的顺序。每个具体 phase 再解析 immutable `TrialInput`，调用 engine：

五种 workload 都由 application 在 Trial 开始前解析为 immutable `TrialInput`。其中包含 Run/Trial
identity、有界 cursor、Trial 专属的 `ResolvedSchedulingPolicy`、duration、drain timeout，以及已经
从 MB 精确换算成整数 bytes 的运行上限。调用方随后只调用：

```python
summary = await load_engine.run_trial(trial_input)
```

公开接口记作 `LoadEngine.run_trial(...)`。`LoadEngine` 不接收 raw workload 配置，不在运行期间查询
或替换 plugin，也不把 queue、heap、task、timer 或 Session runtime 暴露给 policy。Policy 只读取
bounded immutable snapshot，并同步返回一个 typed command；sleep、I/O、事件发布、ID 分配和状态
修改都由 engine 拥有。

`resolve_scheduling_resolution(...)` 在 Run/Trial 装配期冻结五种 workload 的 mode mapping、binding
order、limits 和 policy identity；`resolve_trial_input(...)` 只把 resolution、async feed 和 Trial identity
组合为 engine 输入。warmup 和 measured 使用隔离的 policy 实例，避免随机状态或 Session context 串扰。

## 一个确定性的 async loop

每个 tick 的公共顺序是：

1. 读取一次 monotonic clock；
2. 按 dispatch sequence 处理已经完成的 Attempt；
3. 按 `(due_ns, stable_sequence)` 激活到期 timer；
4. 在 unit/MB 上限内填充 input buffer；
5. 构造 immutable snapshot，获取并校验一个 command；
6. 应用 command 并发布领域事实。

同 tick 内 completion 强制优先于 timer、Permit/due time 和新 input dispatch。多个 completion 按
dispatch sequence 处理，相同到期时间的 timer 使用 stable sequence，因而相同输入、配置、seed、
plugin version 和 completion observations 会产生相同的调度顺序。

## 五种 workload 的差异

| workload | arrival 意义 | 主要容量边界 | Session |
|---|---|---|---|
| `fixed-concurrency` | closed-loop capacity | `concurrency` | 否 |
| `request-rate` | 一个 Trial 级全局 Permit stream | `max_in_flight_requests` | 否 |
| `historical-replay` | prepared history 派生的 absolute due offsets | `max_in_flight_requests` | 否 |
| `fixed-active-sessions` | active Session capacity | `active_sessions`、`max_in_flight_requests` | 是 |
| `session-request-rate` | 一个 Trial 级全局 Turn Permit stream | `max_active_sessions`、`max_in_flight_requests` | 是 |

Permit 只表示 open-loop Logical Request/Turn 机会。fixed concurrency 容量、Session 准入和 think-time
timer 都不会创建 Permit。到期 Permit 无法使用时立即成为 Unmet Permit，不积累 debt，也不会在之后
补发突发流量。

## 生命周期与有界状态

Logical Request 是一次工作负载需求；Attempt 是一次真实协议执行。Retry 复用 Logical Request ID，
但创建新的 Attempt ID。Rejected、Expired、Unmet Permit 和 HTTP failure 是不同事实，headline
totals、throughput 和 goodput 继续以 Logical Request 为口径，Attempt 则逐次持久化供审计。

Session 表示一条有状态 conversation，其中 Turn 串行执行；独立请求不会被伪装成一 Turn Session。
duration 一旦被观察到就不再创建新 Attempt，boundary 前已在途的 Attempt 只进入 drain。drain timeout
或外部 cancellation 走统一 cleanup path，并为受影响的 Logical Request/Session 发布唯一终态。

运行时 input/deferred 状态受 count 和 MB 双上限约束，Attempt task 受 max in-flight 约束，Session
runtime、ready/thinking 引用和 context 分别受 active Session 与 context MB 上限约束。完成的 Attempt
和终止的 Session 在事实发布后释放，不按 Trial 历史规模保留正文或 runtime 对象。

Trial diagnostics 记录 `max_attempt_tasks`、`max_timer_references`、`max_session_references` 及对应的
`remaining_*` 计数。前者用于证明 increasing workload 下引用高水位仍受配置约束，后者在正常完成
后必须为零，用于发现已经离开 active count 但仍被 task/timer/Session collection 保留的对象。
timer 计数同时包括 deferred/think-time heap、scheduled candidate arrival 和 next/active Permit；
Session reference 计数也包括 Permit 已选中但尚未 dispatch 的 Turn candidate。

实现决策见 [ADR-0002](../adr/0002-unify-trial-scheduling-in-load-engine.md)，完整验收证据见
[`bluemap/unified_load_engine_acceptance_audit.md`](../../bluemap/unified_load_engine_acceptance_audit.md)。
当前架构余量和未收口项见[当前架构状态](architecture-status.md)。

调度、运行时序和状态转换见：[统一 LoadEngine 流程图](../architecture/06-load-engine.md)。
