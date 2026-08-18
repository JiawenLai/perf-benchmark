# 统一 LoadEngine 架构

状态：**已实现；[ADR-0002](../.agents/domain/adr/0002-unify-trial-scheduling-in-load-engine.md) 已接受，
[Ticket 12 验收审计](unified_load_engine_acceptance_audit.md) 已完成**

本文记录 Session 执行模块架构讨论中已经达成一致并落地的 canonical 设计。当前实现已删除
彼此独立的 controller `drive`、旧 independent `decide` loop 和 Session-specific runner；五种
workload mode 均通过 `LoadEngine.run_trial(...)` 与唯一 async loop 执行。

## Runtime ownership 深化

在不改变上述公开 seam 与确定性 tick 契约的前提下，Independent 与 Session workload 已迁入
同一 Trial runtime 深模块的两个私有 typed state variant。它们分别拥有 buffered/deferred Logical
Request 或 active/ready/thinking Session、Attempt reference、lifecycle transition、count/MB bounds、
high-water、cleanup 与 immutable final snapshot；Independent request 仍不被重新定义为 Session。
`LoadEngine` 继续拥有 clock、policy invocation、事件发布、duration、drain 与 cancellation 编排。
正常、boundary、drain timeout、invariant failure 和 external cancellation 共用同一幂等 runtime cleanup
合同；合同返回不含 task/container 的 immutable facts 与 final snapshot。`LoadEngine` 只通过
typed intent、immutable view 和 runtime-owned Attempt wait seam 交互，production 与 core code-size
gate 均已恢复至实施前基线内。

## 领域边界

- Session 是 Trial 内一次有状态的 prepared conversation 执行。
- Session 顺序执行一个或多个 Turn，并在 Turn 之间保持对话连续性。
- 独立请求不是只有一个 Turn 的 Session。两者可以共享内部有界的 1..N step 表示，
  但仍是不同的领域事实。
- Logical Request 来源于一个独立输入或一个 Session Turn。
- retry 保留 Logical Request ID，并创建新的 Attempt ID。
- Permit 只表示 open-loop arrival process 产生的一次 Logical Request 准入机会。
  容量可用、Session 到达和 think-time 到期都不是 Permit。

## 目标模块架构

```mermaid
flowchart TB
  subgraph APP["Application Composition"]
    CFG["严格配置 / TrialPlan"] --> REG["冻结 Plugin Registry"]
    REG --> RP["ResolvedSchedulingPolicy<br/>arrival · admission · selection<br/>think-time · context · error"]
    CFG --> TI["TrialInput<br/>run/trial IDs · cursor · duration<br/>drain timeout · count/MB limits"]
    RP --> TI
  end

  TI --> LE["LoadEngine.run_trial()"]

  subgraph ENGINE["LoadEngine 深模块"]
    LE --> LOOP["唯一 async loop"]
    LOOP --> STATE["有界 runtime state<br/>input buffer · deferred requests<br/>active sessions · ready/timers · attempts"]
    LOOP --> SNAP["Immutable snapshot<br/>bounded candidates · generation references"]
    SNAP --> DECIDE["policy.decide(snapshot)"]
    DECIDE --> CMD["封闭 typed commands<br/>只表达领域意图"]
    CMD --> VALIDATE["Generation / eligibility / limit 校验"]
    VALIDATE --> APPLY["生命周期变更 · ID 分配<br/>context 构造 · Attempt dispatch"]
  end

  CLK["Monotonic Clock"] --> LOOP
  CUR["Bounded Cursor Adapter"] --> STATE
  APPLY --> EXEC["Attempt Executor / Protocol Client"]
  EXEC --> LOOP
  APPLY --> PUB["Event Publisher"]
  PUB --> METRIC["Online Metrics"]
  PUB --> STORE["SQLite Facts"]
  PUB --> OBS["Lifecycle / Response Observers"]
```

Application 在执行前解析原始 Pydantic 配置和 plugin binding。`LoadEngine` 只接收一个
冻结的 `TrialInput`，不读取原始 workload 配置，也不按 workload 类型进行路由。

唯一公开执行接口为：

```python
await load_engine.run_trial(trial_input) -> TrialSummary
```

Attempt executor、event publisher、monotonic clock 和 ID source 是 `LoadEngine` 的构造依赖。
`TrialInput` 只是不可变的调用参数，不是新的持久化领域实体。

## 详细执行时序

```mermaid
sequenceDiagram
  autonumber
  participant A as Application
  participant C as Cursor
  participant E as LoadEngine
  participant K as Clock
  participant P as ResolvedPolicy
  participant X as Attempt Executor
  participant V as Event Publisher
  participant S as Result Store

  A->>E: run_trial(frozen TrialInput)
  loop 每个 deterministic tick
    E->>K: monotonic_ns()，本 tick 只读取一次
    E->>X: 收集已完成 Attempt
    E->>E: 按 dispatch sequence 排序 completion
    E->>E: 按 (due_ns, stable_sequence) 激活 timer
    E->>C: 在 unit/MB 上限内填充 input buffer
    C-->>E: Independent 或 ConversationTraceRef candidates
    E->>P: decide(immutable bounded snapshot)
    P-->>E: 一个 typed domain command
    E->>E: 校验 generation、eligibility、limit 和 cause

    alt 存在未处理 completion
      E->>P: completion 强制优先
      P-->>E: complete / retry / advance / end-session / abort
      E->>V: 按顺序发布 Attempt、Request 和 Session 事实
      V->>S: 流式持久化事实
      E->>E: 释放 completion、task 和终止 Session 状态
    else 独立请求候选
      P-->>E: admit / defer / reject
      E->>X: admit 时创建 Logical Request 和 Attempt
      E->>V: RequestScheduled / Started 或 AdmissionTerminated
    else Session 候选
      P-->>E: activate-session 或 dispatch-turn
      E->>P: 私有 context adapter 构造输入
      E->>X: 启动该 Turn 的 Attempt
      E->>V: SessionStarted / RequestScheduled / Started
    end
  end

  Note over E: duration 到达后不再创建任何新 Attempt，包括 retry 和下一 Turn
  E->>V: Deferred→Expired；未执行 Turn→duration_exhausted
  E->>V: TrialDraining(in_flight)
  alt drain 内全部完成
    X-->>E: remaining completions
    E->>V: 按 dispatch sequence 发布终态
  else drain timeout
    E->>X: cancel remaining Attempts
    E->>V: TrialDrainTimedOut
  end
  E-->>A: TrialSummary
```

## 确定性 tick 契约

每个 tick 严格按以下顺序执行：

1. 读取一次 monotonic clock。
2. 按 dispatch sequence 处理已完成 Attempt。
3. 按 `(due_ns, stable_sequence)` 激活 timer。
4. 在 unit 和 MB 上限内填充 input buffer。
5. 构造一份 immutable snapshot。
6. 让 resolved policy 返回一个 typed command。
7. 校验并应用 command，然后发布事件。

已完成 Attempt 强制优先。如果同一 tick 完成多个 Attempt，policy 必须先处理 dispatch
sequence 最小的 completion，之后才能 admit 或 dispatch 新工作。timer 和 input 可以在此期间
变为 ready，但只进入候选状态，不能抢在 completion 之前执行。

## Scheduling policy 接口

`ResolvedSchedulingPolicy` 由正交的 arrival、admission、ready-selection、think-time、context
和 error policy 组合而成。调度 seam 是同步函数：

```python
command = policy.decide(snapshot)
```

决策路径不执行 I/O、sleep、事件发布、系统时钟读取或 runtime 修改。它可以推进 seeded RNG
或 arrival sequence 等确定性私有状态。相同的初始 policy 状态和 snapshot 序列必须产生相同
的 command 序列。

snapshot 只暴露有界的 immutable candidate view，以及带 generation 的稳定引用。它不暴露
prompt、response、cursor、queue、task 或可变 Session runtime。context 构造和结果吸收通过
resolved policy module 内部的私有 context adapter 完成，由 `LoadEngine` 在应用 dispatch 或
completion command 时调用。

command 是 `LoadEngine` 所有的封闭联合类型，只表达 Session 激活、Logical Request
admit/defer/reject、Turn dispatch，以及 complete、retry、advance、end Session、abort Trial
等 Attempt completion 意图。`WAIT`、`STOP`、callback、可执行函数、任意 payload、queue/task
操作、ID 分配和事件发布都不属于 command。

generation 无效、candidate 已不 eligible、completion cause 不兼容、command 未知或突破上限，
都会让 Trial 显式失败。engine 发布不包含 prompt/response 的 scheduler invariant failure 事件，
然后进入统一取消和清理路径；不会静默忽略、自动修正或再次调用 policy。

## 有界内存契约

- Attempt task 数量不超过 `max_in_flight`。
- active Session 数量不超过 `max_active_sessions`。
- ready、thinking 和 in-flight 集合只保存 active Session 的稳定引用，不复制 Session 状态。
- 独立请求的 deferred/pending 集合与 input buffer 共用配置的 unit 上限。
- input buffer 同时受 unit 数和 MB 上限约束。
- Attempt completion 的事实发布后，在同一决策周期释放 completion data 和 task。
- Session 终止事实发布后，在同一决策周期释放 runtime、ready 和 timer 引用。
- 历史 Permit、Attempt 和 Session 只由持久化事实和累计 counter 表示，不保留 runtime 对象。

所有面向用户的内存配置、CLI 文本、文档、diagnostics 和错误信息统一使用 MB，并明确
`1 MB = 1024 × 1024 bytes`。composition 只换算一次，内部继续用整数 bytes 累计和比较。
单个 prepared unit 或动态 Session context 超过配置上限时，必须显式报告其 identity、实际大小
和配置上限；不允许首条数据例外、截断或静默跳过。

## Trial boundary 与 drain

duration 关闭所有新 Attempt 的创建。到达 boundary 后，engine 不再启动独立请求、retry、
Session 下一 Turn 或 timer-ready Turn。Deferred Logical Request 变为 Expired Request；仍有未执行
Turn 的 active Session 以 `duration_exhausted` 失败。boundary 前已在途的 Attempt 在
`drain_timeout_s` 内继续执行。超时后，engine 发布 `TrialDrainTimedOut`，取消剩余 Attempt，
并进入统一清理路径。

## Policy identity 与可复现性

Plugin registry 在 application composition 阶段冻结。每个 warmup 和 Trial 都创建独立的
resolved policy 实例，RNG、arrival cursor 和 admission 状态不得在 warmup 或 sweep Trial 之间
泄漏。冻结的 plugin binding 和 factory 可以复用，有状态的 policy 实例不能复用。

Trial manifest 记录 scheduling plugin 的 category、name、version、规范化配置和顺序。它们的
canonical representation 生成稳定的 `scheduling_policy_hash`；factory 对象 identity 和 runtime
状态不参与 hash。manifest 还记录 `scheduling_contract_version`，覆盖 snapshot/command 语义、
确定性 tick 顺序、boundary/drain 规则和封闭 command 集合。

## 已完成迁移顺序

1. 在旧路径旁增加新 policy、snapshot、command、Trial input 和统一循环。
2. 迁移 fixed concurrency。
3. 迁移 request rate 和 historical replay。
4. 迁移 fixed active Sessions。
5. 迁移 Session request rate。
6. 将 application composition 和 warmup 切换到 Trial 级入口。
7. 验证全部模式、确定性顺序、生命周期事实和内存上界。
8. 删除旧 `drive`、旧 `decide` loop、`session_rate.py` 和临时 adapter。

迁移已按上述 expand-contract 顺序完成，未保留永久的 legacy `controller=` facade。

## 验收契约

验收采用领域事实语义等价和新的确定性事件顺序契约，不要求与旧 scheduler byte-for-byte
或 event-for-event 相同。

- 五种 workload mode 各有一条完整 happy-path contract scenario。
- 独立请求和 Session 分别覆盖适用的 defer/reject/retry、duration、drain timeout、cancel 和
  cursor exhausted 场景。
- 五种 workload mode 分别覆盖 Attempt completion、timer activation 和 input available 同 tick
  碰撞的场景。
- 内存测试使用递增数据量，并断言 runtime high-water mark 始终不超过配置的 count/MB 上限。
- contract test 只调用 `LoadEngine.run_trial(...)`，注入 deterministic adapter，并断言返回摘要、
  emitted events、persisted facts 和外部 Attempt record。
- policy unit test 使用私有 immutable snapshot-to-command seam。测试不读取 queue、heap、task、
  timer handle、cursor position 或可变 Session state。

逐项测试证据、持久化 identity 检查和非 E2E 发布门禁记录在
[Unified LoadEngine acceptance audit](unified_load_engine_acceptance_audit.md)。
