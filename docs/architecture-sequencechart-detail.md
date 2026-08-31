# perf-benchmark 整体框架（细化）- 时序图版

> 该时序图基于 `该工作树路径`。

```mermaid
sequenceDiagram
  autonumber
  participant U as 用户/CI
  participant M as perf_benchmark.__main__.console_main
  participant A as perf_benchmark.app.main
  participant Cfg as perf_benchmark.app.config.load_config
  participant CO as perf_benchmark.pipeline.coordinator.Coordinator
  participant Reg as perf_benchmark.plugins.create_registry
  participant HR as perf_benchmark.hooks.create_registry
  participant HD as perf_benchmark.hooks.dispatcher.EventDispatcher
  participant Cx as perf_benchmark.pipeline.context.RunContext
  participant ST as perf_benchmark.pipeline.coordinator._StageLifecycle
  participant STM as perf_benchmark.pipeline.streaming.StreamingInput
  participant TR as perf_benchmark.pipeline.trials.TrialController
  participant TL as perf_benchmark.pipeline.trials._TrialScope
  participant EX as perf_benchmark.pipeline.execution.ExecutionEngine
  participant SchL as perf_benchmark.plugins.scheduler.closed_loop.ClosedLoopScheduler
  participant SchS as perf_benchmark.plugins.scheduler.sweep_concurrency.SweepConcurrencyScheduler
  participant RL as perf_benchmark.plugins.scheduler._closed_loop.run_closed_loop
  participant PE as perf_benchmark.plugins.executor.openai_chat.OpenAIChatRuntime
  participant RT as perf_benchmark.runtime.http.HttpTransport
  participant SS as perf_benchmark.plugins.saver.sqlite.SQLiteResultSink
  participant MT as perf_benchmark.plugins.metrics.standard.StandardMetricsRuntime
  participant EXR as perf_benchmark.plugins.exporter.console.ConsoleExporter
  participant Ex as perf_benchmark.core.models.Run

  U->>M: console_main(argv)
  M->>A: parser()
  M->>A: run_config(config_path)
  A->>Cfg: load_config(path)
  Cfg-->>A: config, base_dir

  A->>CO: Coordinator()
  CO->>Reg: create_registry()
  CO->>HR: create_hook_registry()
  A->>CO: execute(config, base_dir)

  CO->>CO: _validate(config)
  CO->>HD: EventDispatcher(run, hook_registry, config["hooks"], HookContext)
  CO->>HD: dispatch RUN_BEFORE_START (intercept)
  CO->>Ex: Run(name=...)
  CO->>Cx: RunContext(run_id,run_name,config,base_dir,events,cancellation)

  CO->>HD: emit RUN_STARTED

  CO->>CO: StageRegistry.STAGES 逐阶段加载
  CO->>STM: StreamingInput.open(run, ctx, stages, loader, normalizer, selector)
  STM->>ST: _StageLifecycle.start('loader')
  STM->>LO: OpenQAJsonLinesLoader.open(run, ctx.stage('loader'))
  LO-->>STM: OpenQADatasetSource.batches()
  STM->>ST: _StageLifecycle.start('normalization')
  STM->>NM: OpenQANormalization.transform(source, run, stage_ctx)
  STM->>ST: _StageLifecycle.start('selector')
  STM->>SL: TokenLengthSelector.select(normalized, run, stage_ctx)
  STM-->>CO: StreamingInput (持有 _ReplayStore)

  CO->>CO: _create('executor'), _create('metrics'), _create('saver')
  CO->>MT: StandardMetrics.bind(run, ctx.stage('metrics'))
  CO->>SS: SQLiteResultSink.open(run, ctx.stage('saver'))
  CO->>ST: _StageLifecycle.start('scheduler')

  loop Trial 调度（由调度器插件控制）
    alt closed_loop
      CO->>SchL: ClosedLoopScheduler.schedule(trials, ctx.stage('scheduler'))
      SchL->>TR: trials.open(TrialSpec)
    else sweep_concurrency
      CO->>SchS: SweepConcurrencyScheduler.schedule(trials, ctx.stage('scheduler'))
      SchS->>TR: trials.open(TrialSpec in nested loops)
    end

    TR-->>CO: TrialExecution 上下文进入
    CO->>TL: _TrialScope.__aenter__
    TL->>HD: TRIAL_BEFORE_START intercept
    TL->>MT: open_trial(Trial)
    TL->>EX: OpenAIChatFactory.create(trial, trial_ctx)
    TL->>PE: OpenAIChatRuntime(settings)
    EX->>PE: Runtime.prepare(run, trial_ctx)

    TL-->>TL: TrialExecution{trial, sessions, runner}
    TL-->>CO: ready execution context

    CO->>EX: ExecutionEngine.run(session=decode_sessions.next())
    loop For each session in TrialExecution.sessions
      RL->>RL: queue/worker 协调 (produce/worker)
      RL->>EX: runner.run(session)
      EX->>HD: SESSION_BEFORE_START intercept
      EX->>HD: SESSION_STARTED emit

      loop For each turn in session.turns
        EX->>EX: _run_turn(session, turn)
        EX->>HD: TURN_BEFORE_EXECUTE intercept
        EX->>HD: TURN_STARTED / TURN_ATTEMPT_STARTED / REQUEST_QUEUED emit
        EX->>PE: execute_turn(session, turn, trial_ctx)
        PE->>HD: REQUEST_BEFORE_SEND intercept
        PE->>RT: HttpTransport.prepare / post(url, body, headers)
        alt stream=True
          PE->>RT: HttpResponse.chunks()
          RT-->>PE: SSE chunks
          PE->>SSP: sse.consume(response, turn, trial_ctx)
          SSP-->>PE: response messages
        else stream=False
          PE->>RT: HttpResponse.json_received()
          RT-->>PE: payload + ns
          PE-->>EX: response messages
        end
        PE-->>EX: response messages / errors
        EX->>HD: TURN_ATTEMPT_COMPLETED / TURN_ATTEMPT_FAILED
        EX->>HD: metrics.complete_turn(turn)
        EX->>SS: write_turn(turn)
        EX->>HD: TURN_COMPLETED / TURN_FAILED / TURN_CANCELLED
      end

      EX->>HD: session.complete emit
      EX->>SS: write_session(session)
      EX-->>TR: session done
    end

    CO->>EX: ExecutionEngine.close(outcome)
    EX->>PE: Runtime.close()
    EX-->>TL: _TrialScope._finish
    TL->>MT: collector.finalize(trial)
    TL->>SS: write_metric_points(points)
    TL->>MT: MetricsRuntime.close()
    TL->>SS: write_trial(trial)
    TL->>HD: TRIAL_COMPLETED emit
  end

  CO->>SS: finalize(run)
  CO->>SS: close()
  CO->>HD: exporter Plugin.export(run.id, results, ctx.stage('exporter'))
  CO->>MT: MetricsRuntime.close()
  CO->>EXR: ConsoleExporter.export(run.id, ResultReader, stage_ctx)
  CO->>HD: run terminal events
  CO-->>A: Run
  A-->>M: return 0/1
  M-->>U: print({"run_id","status","metrics","artifacts"})
```

## 三、可确认的执行路径结点（按对象）

- `console_main -> run_config -> Coordinator.execute -> StreamingInput.open -> TrialController.open -> ExecutionEngine.run`
- `ExecutionEngine.run -> OpenAIChatRuntime.execute_turn -> HttpTransport.post -> sse.consume`（流式）
- `ExecutionEngine.close -> StandardMetricsRuntime.finalize -> SQLiteResultSink.finalize -> ConsoleExporter.export`
