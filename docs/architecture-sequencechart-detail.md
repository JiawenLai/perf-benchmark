# perf-benchmark 框架调用链（细化）- 时序图版

> 目标：把关键对象按真实时序展开，保留主干与重要协作对象。

```mermaid
sequenceDiagram
  autonumber
  participant U as 用户/CI
  participant CLI as cli.runtime._main
  participant TUI as tui.app / HeadlessRunService
  participant WEB as application.run.run_service.WebRunService
  participant RD as run_benchmark
  participant CFG as config.loader
  participant BD as config.benchmark_definition
  participant REG as plugins.host.registry.PluginRegistry
  participant ASY as application.composition.assembly
  participant PRE as application.preparation.workload_preparer
  participant DS as application.preparation.dataset_preparation
  participant TR as application.preparation.trial_assembly
  participant SCH as application.composition.scheduling_plan
  participant EXEC as application.execution.load_executor.LoadExecutor
  participant PHASE as application.execution.phase_execution.TrialPhaseExecutor
  participant EN as engine.kernel.load_engine.LoadEngine
  participant PT as plugins.host.contracts.ProtocolProvider
  participant CTL as application.run.run_control.RunControlService
  participant RP as application.run.benchmark.ResultProcessor
  participant OUT as reporter/exporter/result-sink

  %% CLI/TUI/Web 命令选择
  U->>CLI: run / observe / tui / web 命令
  alt Web/控制流
    CLI->>WEB: run_web / run_service.run
    WEB->>CTL: RunControlService.create()
  else TUI
    CLI->>TUI: tui.app.start()
    TUI->>RD: HeadlessRunService.execute()
  else CLI Headless
    CLI->>RD: run_benchmark()
  end

  %% 定义编译
  RD->>CFG: load_benchmark(config_path, overrides)
  CFG->>CFG: load_definition_document()
  CFG->>CFG: _resolve_paths()
  CFG->>CFG: _apply_path()
  CFG->>CFG: _apply_override()
  CFG->>BD: compile_definition(BenchmarkDefinition)
  BD->>BD: compile_mapping(mapping)
  BD-->>CFG: BenchmarkCompilation
  CFG-->>RD: BenchmarkCompilation

  %% 插件注册与组装快照
  RD->>REG: plugin_registry()
  REG->>REG: discover()
  REG->>REG: register(PluginSpec)
  REG-->>REG: PluginInstance
  REG->>REG: resolve()
  REG->>REG: create()
  REG->>REG: freeze()
  RD->>ASY: build_plugin_graph(BenchmarkCompilation, PluginInstances)
  ASY-->>RD: PluginGraph, create_run_snapshot()
  ASY-->>RD: RunSnapshot

  %% 准备阶段
  RD->>PRE: WorkloadPreparer.prepare(PreparationIntent)
  PRE->>PRE: ExecutionConfig / ExecutionPlan
  PRE->>DS: prepare_application_dataset()
  DS-->>PRE: PreparedDataset
  PRE->>TR: prepare_trial_run()
  TR-->>PRE: TrialDescription, TrialAssemblyPlan, PreparedTrialRun, ExecutableTrialPlan
  PRE->>SCH: resolve_scheduling_resolution()
  SCH-->>PRE: SchedulingResolution
  PRE-->>RD: ExecutionPlan

  %% 运行控制（可选）
  RD-->>CTL: RunControlService.wait(run_id)
  CTL-->>RD: run state updates

  %% 真实执行循环
  loop for each Trial in ExecutionPlan
    RD->>EXEC: LoadExecutor.execute(LoadExecutionIntent)
    EXEC->>EXEC: _prepare_trial_run()
    EXEC->>PHASE: TrialPhaseExecutor.execute(PhaseIntent)
    PHASE->>SCH: resolve_trial_input(trial, scheduling)
    SCH-->>PHASE: SelectionCompilation, WorkloadCompilation, FrozenWorkloadCompilation
    PHASE->>PHASE: _run_phase(LoadEngineIntent)
    PHASE->>EN: LoadEngine.run_trial()

    EN->>EN: _fill_trial_buffer()
    EN->>EN: _wait_for_trial_progress()
    EN->>EN: _apply_trial_admission()
    EN->>EN: run policies + kernels
    EN->>PT: ProtocolProvider/TargetDiagnosticsContract
    PT-->>EN: diagnostics / health / telemetry
    EN->>EN: _complete_trial()
    EN->>EN: _complete_run()
    EN->>EN: complete_run_facts()
    EN-->>PHASE: result_projection
    PHASE-->>EXEC: TrialApplicationResult
    EXEC-->>RD: LoadExecutionSummary
  end

  %% 后处理收敛
  RD->>RP: ResultProcessor.process(BenchmarkCompilation, ExecutionSummary)
  RP->>RP: _post_process_projection()
  RP->>OUT: write result-sink / reporter / exporter
  OUT-->>RP: report ready
  RP-->>RD: projection payload

  %% 返回
  RD-->>U: 命令执行完成
  U->>U: 查看 CLI 输出、报告文件或 Web/TUI 状态面板
```

## 补充说明
- `RunSnapshot` 与 `PluginGraph` 在单次运行里起“边界不可变”作用；运行时一般不重复重建插件注册树。
- `LoadEngine.run_trial` 是统一内核，覆盖各类 workload 的实际执行入口。
- `ResultProcessor._post_process_projection` 连接到 reporter/exporter/result-sink（视配置可输出 stdout / 文件 / 外部接收端）。
