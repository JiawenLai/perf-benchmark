# perf-benchmark 38cf 代码数据流（RunContext / TrialContext / StageContext）

> 基于 `38cf` 工作树代码核验结果生成。核心结论：你的原始理解基本正确，`RunContext` 不是领域对象容器；主数据与 `Session/Turn` 的主通道来自 `StreamingInput -> ReplayStore -> decode_sessions`。

## 一、主图（Mermaid）

```mermaid
flowchart TD
  subgraph R["Run 组装与生命周期"]
    C["Coordinator.execute(config)"]
    C --> V["_validate(config)"]
    C --> Lg["configure_logging + load_configured_hooks"]
    Lg --> Rn["new Run + EventDispatcher"]
    Rn --> Hb["intercept(RUN_BEFORE_START)"]
    Hb --> Ctx["RunContext(run_id, run_name, config, base_dir, events, cancellation)"]
    Ctx --> Ls["_StageLifecycle.start(loader, normalization, selector)"]
    Ls --> SI["StreamingInput.open(...)"]
    SI --> EB["executor.bind -> OpenAIChatExecutor.bind"]
    Ctx --> EB
    EB --> EF["executor_factory = OpenAIChatFactory"]
    Ctx --> MB["metrics.bind -> StandardMetrics.bind"]
    MB --> MR["metrics_runtime = StandardMetricsRuntime.start"]
    Ctx --> SB["saver.open -> SQLiteSaver.open"]
    SB --> SN["Result sink: SQLiteResultSink + AsyncBatchWriter"]
    Ctx --> SCH["scheduler.schedule (closed_loop / sweep_concurrency)"]
  end

  subgraph S["输入流 -> 可重放数据"]
    SI --> LO["OpenQAJsonLinesLoader.open"]
    LO --> NZ["OpenQANormalization.transform"]
    NZ --> SE["TokenLengthSelector.select"]
    SE --> RS["ReplayStore.append -> canonical DuckDB 表"]
    RS --> SS["StreamingInput.sessions(trial)"]
    SS --> DS["decode_sessions(replay.batches, trial) -> Session / Turn"]
  end

  subgraph T["Trial 打开与执行闭环"]
    SCH --> SC["TrialController.open(TrialSpec)"]
    SC --> TE["_TrialScope.__aenter__ : owner.active = True"]
    TE --> TO["Trial = Run.register_trial"]
    TO --> TM["ctx.for_trial(run, trial)"]
    TM --> OM["metrics.open_trial -> StandardMetricsCollector"]
    TM --> XF["executor_factory.create -> OpenAIChatRuntime"]
    XF --> EN["ExecutionEngine.open(prepared)"]
    TE --> SNF["execution.sessions = streaming_input.sessions(trial)"]
    EN --> RN["run_closed_loop(execution, concurrency)"]
    RN --> PQ["producer: queue.put(session)"]
    RN --> WK["worker: run(session) / cancel(session)"]
    WK --> ER["ExecutionEngine.run(session)"]
    ER --> HB["intercept(SESSION_BEFORE_START)"]
    ER --> SW["sink.write_session(session)"]
    ER --> RSL["for turn in session.turns -> _run_turn"]
    RSL --> TB["intercept(TURN_BEFORE_EXECUTE)"]
    TB --> RT["runtime.execute_turn(session, turn)"]
    RT --> BS["OpenAIChatRuntime.execute_turn"]
    BS --> RSN["intercept(REQUEST_BEFORE_SEND)"]
    BS --> HT["HttpTransport.post"]
    HT --> CK["sse.consume(response)"]
    CK --> CKR["record('stream.chunk') / STREAM_CHUNK_RECEIVED"]
    CKR --> US["usage.received -> record('usage.received')"]
    CKR --> TF["_finish_turn(turn)"]
    BS -->|异常| FE["REQUEST/turn error path"]
    TF --> MC["metrics.complete_turn(turn)"]
    MC --> WT["sink.write_turn(turn)"]
    WT --> TEV["TURN_COMPLETED/FAILED/CANCELLED emit"]
    ER --> FS["_finish_session + record('session.completed')"]
    FS --> CN["ExecutionEngine.close(outcome)"]
    CN --> TL["_TrialScope._finish"]
    TL --> MF["metrics.finalize(trial)"]
    MF --> WP["sink.write_metric_points(points)"]
    TL --> WT2["sink.write_trial + run.observe_trial"]
    TL --> TC["emit(TRIAL_COMPLETED) + ctx.trial/reset, measurements/reset"]
  end

  subgraph F["Run 收口"]
    C --> RN0["if cancelled: run.finish(cancelled) else run.finish()"]
    RN0 --> MF0["metrics_runtime.finalize(run)"]
    MF0 --> WP0["sink.write_metric_points(run-level repetitions)"]
    WP0 --> SNF0["sink.finalize(run) -> SQLiteResultReader"]
    SNF0 --> EX["exporter.export(run_id, result_reader)"]
    EX --> RP["emit RUN_COMPLETED / RUN_FAILED / RUN_CANCELLED"]
  end

  subgraph E["回收"]
    C --> CL["finally: streaming_input.close / sink.close / metrics_runtime.close / dispatcher.close"]
  end
```

## 二、核心组件职责（对照你的摘要）

- `RunContext`（[pipeline/context.py]）
  - 持有：`run_id/run_name/config/base_dir/events/cancellation`
  - `trial`、`measurements` 仅作为当前 Trial 运行态共享对象（当前串行时安全）
  - 方法：`stage(name)`、`record(...)`、`for_trial(run, trial)`

- `StageContext`（[pipeline/context.py]）
  - 对单个 Stage Plugin 暴露：`run`、`stage`、`plugin`、`settings`
  - `base_dir` 委托 `run.base_dir`

- `TrialContext`（[pipeline/context.py]）
  - 绑定到 Trial 运行实例，包含 `domain_run`, `trial`, `events`, `cancellation`
  - `record` 自动补齐 `trial_id`

- 流式输入
  - `StreamingInput.open` 串接 `loader -> normalization -> selector`
  - `selector` 批写入 `_ReplayStore`（DuckDB）而非直接入 `Scheduler`
  - `StreamingInput.sessions()` 使用 `decode_sessions` 将 batch 重放为 `Session`

- Scheduler 与 Trial 并发边界
  - `run_closed_loop`：bounded queue + worker 并发消费 session
  - 仍为每个 Trial 维度创建 `ExecutionEngine`
  - `TrialController._TrialScope` 有 `owner.active` 串行约束

## 三、事件/测量链路（按实现）

- 主路径事件：`RUN_*`, `SESSION_*`, `TURN_*`, `REQUEST_*`, `SCHEDULER_*` 通过 `EventDispatcher` 发出
- 测量事实：`RunContext.record` -> `MetricsCollector.record`（标准指标运行时）
  - turn 级：`request.started/request.finished/stream.chunk/usage.received`
  - session 级：`session.completed`
  - trial 级：`metrics.finalize` 写入 `metric_windows/metric_points`

## 四、结论

当前实现与你给的“数据流分层”是一致的，只有一处应强调：

- `Selector` 的输出并未直接被 `Scheduler` 消费，而是先落入 `ReplayStore`（`canonical`），再从 `Trial` 维度重放。
