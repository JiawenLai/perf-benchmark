# perf-benchmark 整体框架（细化）- 流程图版

> 按该代码路径 `该工作树路径` 的实际实现重构，尽量只使用真实存在的函数/类/数据类型名串起主链。

## 一、端到端主链

```mermaid
flowchart TD
  subgraph Entry[入口与配置]
    A1[perf_benchmark.__main__.console_main]
    A2[perf_benchmark.app.main.parser]
    A3[perf_benchmark.app.main.run_config]
    A4[perf_benchmark.app.config.load_config]
    A1 -->|argparse args| A2 --> A3
    A3 --> A4
  end

  subgraph Core[Coordinator 与上下文]
    B1[perf_benchmark.pipeline.coordinator.Coordinator.__init__]
    B2[perf_benchmark.plugins.create_registry]
    B3[perf_benchmark.hooks.create_registry]
    B4[perf_benchmark.pipeline.coordinator.Coordinator._validate]
    B5[perf_benchmark.hooks.discovery.load_configured]
    B6[perf_benchmark.core.models.Run]
    B7[perf_benchmark.hooks.dispatcher.EventDispatcher]
    B8[perf_benchmark.pipeline.context.RunContext]
    B9[perf_benchmark.pipeline.coordinator.Coordinator.execute]
    A3 --> B9
    B9 --> B4
    B9 --> B2
    B9 --> B3
    B9 --> B5
    B9 --> B6
    B9 --> B7
    B9 --> B8
  end

  subgraph Hooks[钩子机制]
    C1[perf_benchmark.hooks.dispatcher.EventDispatcher.emit]
    C2[perf_benchmark.hooks.dispatcher.EventDispatcher.intercept]
    C3[perf_benchmark.hooks.dispatcher.EventDispatcher._work]
    C4[perf_benchmark.hooks.contracts.LifecycleHook.handle]
    C5[perf_benchmark.hooks.contracts.HookContext]
    C6[perf_benchmark.core.lifecycle.LifecycleEvent]
    B7 --> C1
    B7 --> C2
    C1 --> C6
    C2 --> C4
    C1 --> C3
    C3 --> C4
    C4 --> C5
  end

  subgraph Stage[阶段注册与创建]
    D1[perf_benchmark.pipeline.registry.StageRegistry]
    D2[perf_benchmark.pipeline.registry.PluginSpec]
    D3[perf_benchmark.plugins.register_plugins]
    D4[perf_benchmark.plugins.loader.openapi_jsonl.register]
    D5[perf_benchmark.plugins.normalization.openqa.OpenQANormalization]
    D6[perf_benchmark.plugins.selector.token_length.TokenLengthSelector]
    D7[perf_benchmark.plugins.executor.openai_chat.OpenAIChatExecutor]
    D8[perf_benchmark.plugins.scheduler.closed_loop.ClosedLoopScheduler]
    D9[perf_benchmark.plugins.scheduler.sweep_concurrency.SweepConcurrencyScheduler]
    D10[perf_benchmark.plugins.metrics.standard.StandardMetrics]
    D11[perf_benchmark.plugins.saver.sqlite.SQLiteSaver]
    D12[perf_benchmark.plugins.exporter.console.ConsoleExporter]
    D13[perf_benchmark.pipeline.coordinator.Coordinator._create]
    B9 --> D3
    D3 --> D1
    B9 --> D13
  end

  subgraph Pipeline[数据流水线与会话流]
    E1[perf_benchmark.pipeline.streaming.StreamingInput.open]
    E2[perf_benchmark.pipeline.streaming.StreamingInput.sessions]
    E3[perf_benchmark.pipeline.streaming.decode_sessions]
    E4[perf_benchmark.pipeline.streaming.CANONICAL_SCHEMA]
    E5[perf_benchmark.pipeline.streaming._ReplayStore]
    E6[perf_benchmark.pipeline.coordinator._StageLifecycle]
    E7[perf_benchmark.plugins.loader.openqa_jsonl.OpenQAJsonLinesLoader.open]
    E8[perf_benchmark.plugins.normalization.openqa.OpenQANormalization.transform]
    E9[perf_benchmark.plugins.selector.token_length.TokenLengthSelector.select]
    B9 --> E1
    B9 --> E6
    B9 --> D13
    D13 --> E7
    D13 --> E8
    D13 --> E9
    E1 --> E6
    E1 --> E4
    E1 --> E5
    E6 -->|start/complete| E2
    E2 --> E3
  end

  subgraph Trial[Trial 调度与执行]
    F1[perf_benchmark.pipeline.coordinator.Coordinator.execute]
    F2[perf_benchmark.pipeline.trials.TrialController]
    F3[perf_benchmark.pipeline.trials._TrialScope]
    F4[perf_benchmark.pipeline.trials.TrialController.open]
    F5[perf_benchmark.pipeline.trials._TrialScope.__aenter__]
    F6[perf_benchmark.pipeline.trials._TrialScope._finish]
    F7[perf_benchmark.pipeline.contracts.TrialSpec]
    F8[perf_benchmark.pipeline.contracts.TrialExecution]
    F9[perf_benchmark.pipeline.execution.ExecutionEngine]
    F10[perf_benchmark.plugins.scheduler._closed_loop.run_closed_loop]
    F11[perf_benchmark.plugins.scheduler.closed_loop.ClosedLoopScheduler.schedule]
    F12[perf_benchmark.plugins.scheduler.sweep_concurrency.SweepConcurrencyScheduler.schedule]
    F13[perf_benchmark.pipeline.execution.ExecutionEngine.run]
    F14[perf_benchmark.pipeline.execution.ExecutionEngine._run_turn]
    F15[perf_benchmark.pipeline.execution.ExecutionEngine._finish_turn]
    F16[perf_benchmark.pipeline.execution.ExecutionEngine._finish_session]
    F17[perf_benchmark.pipeline.execution._interruptible]
    F18[perf_benchmark.core.models.Trial]
    F19[perf_benchmark.core.models.Session]
    F20[perf_benchmark.core.models.Turn]
    F1 --> F2 --> F4 --> F5 --> F8
    F5 --> F13
    F11 --> F10
    F12 --> F10
    F10 --> F13
    F13 --> F14 --> F17 --> F18
    F14 --> F19 --> F20
    F14 --> F15 --> F16
    F16 --> F6
  end

  subgraph Execute[执行器与请求]
    G1[perf_benchmark.plugins.executor.openai_chat.OpenAIChatFactory]
    G2[perf_benchmark.plugins.executor.openai_chat.OpenAIChatRuntime]
    G3[perf_benchmark.plugins.executor.openai_chat.runtime.OpenAIChatRuntime.prepare]
    G4[perf_benchmark.plugins.executor.openai_chat.runtime.OpenAIChatRuntime.execute_turn]
    G5[perf_benchmark.plugins.executor.openai_chat.runtime.OpenAIChatRuntime.close]
    G6[perf_benchmark.plugins.executor.openai_chat.sse.consume]
    G7[perf_benchmark.runtime.http.HttpTransport.prepare]
    G8[perf_benchmark.runtime.http.HttpTransport.post]
    G9[perf_benchmark.runtime.http.HttpResponse.chunks]
    G10[perf_benchmark.runtime.http.HttpResponse.json_received]
    F1 --> G1 --> G2
    F14 --> G3
    F14 --> G4
    G4 --> C2
    G4 --> G6
    G6 --> G9
    G4 --> G10
    G4 --> G5
    G4 --> G7
    G4 --> G8
  end

  subgraph MetricsSaverExporter[度量/持久化]
    H1[perf_benchmark.plugins.metrics.standard.StandardMetricsRuntime]
    H2[perf_benchmark.plugins.metrics.standard.runtime.StandardMetricsCollector]
    H3[perf_benchmark.plugins.metrics.standard.runtime.StandardMetricsRuntime.open_trial]
    H4[perf_benchmark.plugins.metrics.standard.runtime.StandardMetricsRuntime.finalize]
    H5[perf_benchmark.plugins.metrics.standard.runtime.StandardMetricsRuntime.close]
    H6[perf_benchmark.plugins.metrics.standard.runtime.StandardMetricsCollector.record]
    H7[perf_benchmark.plugins.metrics.standard.runtime.StandardMetricsCollector.complete_turn]
    H8[perf_benchmark.plugins.metrics.standard.runtime.StandardMetricsCollector.finalize]
    H9[perf_benchmark.plugins.saver.sqlite.SQLiteResultSink]
    H10[perf_benchmark.plugins.saver.sqlite.SQLiteResultReader]
    H11[perf_benchmark.plugins.saver.sqlite.SQLiteSaver.open]
    H12[perf_benchmark.pipeline.trials._TrialScope._finish]
    H13[perf_benchmark.plugins.saver.sqlite.SQLiteResultSink.write_turn]
    H14[perf_benchmark.plugins.saver.sqlite.SQLiteResultSink.write_session]
    H15[perf_benchmark.plugins.saver.sqlite.SQLiteResultSink.write_trial]
    H16[perf_benchmark.plugins.saver.sqlite.SQLiteResultSink.finalize]
    H17[perf_benchmark.plugins.saver.sqlite.SQLiteSaver.export]
    H18[perf_benchmark.plugins.exporter.console.ConsoleExporter.export]
    F9 --> H3
    F13 --> H6
    F14 --> H6
    F15 --> H7
    F12 --> H8
    F9 --> H5
    F5 --> H13
    F6 --> H14
    F6 --> H15
    B9 --> H10
    B9 --> H16
    B9 --> H18
    F9 --> H12
    H11 --> H10
  end

  subgraph Output[输出]
    I1[perf_benchmark.app.main.run_config JSON 输出]
    I2[perf_benchmark.pipeline.coordinator.Coordinator.execute return Run]
    I3[perf_benchmark.core.models.Run.status]
    I4[perf_benchmark.core.models.Run.metrics]
    I5[perf_benchmark.core.models.Run.artifacts]
    F9 --> I1
    B9 --> I2 --> I1
  end
```

## 二、关键数据类型（按代码中的类型）

- 配置层：`dict`, `Path`, `Run`, `RunContext`, `HookContext`, `LifecycleEvent`
- 流水线契约：`LoaderPlugin`, `NormalizationPlugin`, `SelectorPlugin`, `ExecutorPlugin`, `SchedulerPlugin`, `MetricsPlugin`, `SaverPlugin`, `ExporterPlugin`
- 执行契约：`TrialExecution`, `TrialSpec`, `TrialController`, `SessionRunner`, `ExecutorRuntime`, `ResultSink`, `MetricsRuntime`, `MetricPoint`
- 数据模型：`Turn`, `Session`, `Trial`, `Run`
- 运行过程辅助：`StageContext`, `TrialContext`, `MeasurementFact`, `PluginSpec`, `HookSpec`

## 三、说明

- 这版代码里已经去掉了旧版本的 `config.loader` / `run_service` / `plugins.host` 分层，核心入口是 `Coordinator.execute`。
- 流控阶段固定围绕 `StageRegistry.STAGES = (loader, normalization, selector, executor, scheduler, metrics, saver, exporter)`。
- 运行结束由 `Coordinator.execute` 一次性完成：执行完试验 -> 汇总指标 -> `saver.finalize` -> exporter.export。
