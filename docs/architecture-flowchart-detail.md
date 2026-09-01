# perf-benchmark 框架调用链（细化）- 流程图版

> 目标：只用具体的函数/类/数据类型名，把从入口到结果的完整主流程串起来。

```mermaid
flowchart TD
  %% ===== 入口与路由 =====
  subgraph Entrypoint[入口与命令分发]
    A1[__main__.console_main] --> A2[cli.entrypoint.console_main]
    A2 --> A3[cli.runtime.main]
    A3 --> A4[cli.runtime._main(argv)]
    A4 --> A5[cli.runtime.build_parser]
    A4 --> A6[cli.runtime.run_with_console]
    A4 --> A7[cli.runtime.run_tui]
    A4 --> A8[cli.runtime.run_stats]
    A4 --> A9[cli.runtime.run_export]
    A4 --> A10[cli.runtime.run_observe]
    A4 --> A11[cli.runtime.run_sync]
  end

  %% ===== 配置加载与编译 =====
  subgraph Config[定义加载与编译]
    B1[cli.runtime.run_with_console] --> B2[config.loader.load_benchmark]
    B2 --> B3[config.loader.load_definition_document]
    B2 --> B4[config.loader._resolve_paths]
    B2 --> B5[config.loader._apply_path]
    B2 --> B6[config.loader._apply_override]
    B2 --> B7[benchmark_definition.compile_definition]
    B7 --> B8[benchmark_definition.compile_mapping]
    B8 --> B9[BenchmarkDefinition]
    B8 --> B10[BenchmarkChassisDefinition]
    B8 --> B11[FactStoreDefinition]
    B8 --> B12[PluginDefinition]
    B8 --> B13[BenchmarkCompilation]
    B13 --> B14[manifest() / plugin(kind)]
  end

  %% ===== 插件系统 =====
  subgraph PluginSystem[插件解析与冻结]
    C1[plugins.host.registry.plugin_registry] --> C2[PluginRegistry.register]
    C2 --> C3[PluginSpec]
    C1 --> C4[PluginRegistry.discover]
    C4 --> C5[PluginInstance]
    C1 --> C6[PluginRegistry.resolve]
    C6 --> C7[PluginRegistry.create]
    C1 --> C8[PluginRegistry.freeze]
    C8 --> C9[PluginRegistry (frozen)]
  end

  %% ===== 组装执行快照 =====
  subgraph Assembly[运行图谱组装]
    D1[application.composition.assembly.build_plugin_graph] --> D2[PluginGraph]
    D1 --> D3[application.composition.assembly.create_run_snapshot]
    D3 --> D4[RunSnapshot]
  end

  %% ===== 调度与执行服务分发 =====
  subgraph RunService[运行服务分发]
    E1[application.run.benchmark.run_benchmark] --> E2[application.run.run_service.HeadlessRunService.execute]
    E1 --> E3[application.run.run_service.WebRunService.execute]
    E1 --> E4[application.run.run_control.RunControlService.create]
    E1 --> E5[application.run.run_service.WebRunService/HeadlessRunService.start]
    E1 --> E6[application.run.run_service.WebRunService/HeadlessRunService.wait]
    E1 --> E7[application.run.run_control.RunControlService.wait]
  end

  %% ===== 准备阶段 =====
  subgraph Prepare[准备阶段]
    F1[application.preparation.workload_preparer.WorkloadPreparer.prepare] --> F2[PreparationIntent]
    F1 --> F3[ExecutionConfig]
    F1 --> F4[application.preparation.dataset_preparation.prepare_application_dataset]
    F4 --> F5[PreparedDataset]
    F1 --> F6[application.preparation.trial_assembly.prepare_trial_run]
    F6 --> F7[TrialDescription]
    F6 --> F8[TrialAssemblyPlan]
    F6 --> F9[PreparedTrialRun]
    F6 --> F10[ExecutableTrialPlan]
    F1 --> F11[application.composition.scheduling_plan.resolve_scheduling_resolution]
    F11 --> F12[SchedulingResolution]
    F1 --> F13[application.composition.scheduling_plan.resolve_trial_input]
    F13 --> F14[SelectionCompilation]
    F13 --> F15[FrozenModel]
    F1 --> F16[ExecutionPlan]
  end

  %% ===== 执行阶段 =====
  subgraph Execute[执行阶段]
    G1[application.execution.load_executor.LoadExecutor.execute] --> G2[LoadExecutionIntent]
    G2 --> G3[application.execution.load_executor._prepare_trial_run]
    G2 --> G4[application.execution.phase_execution.TrialPhaseExecutor.execute]
    G4 --> G5[PhaseIntent]
    G4 --> G6[application.execution.phase_execution._run_phase]
    G6 --> G7[composition.scheduling_plan.resolve_trial_input]
    G7 --> G8[WorkloadCompilation]
    G7 --> G9[FrozenWorkloadCompilation]
    G7 --> G10[DatasetCapabilities]
    G6 --> G11[engine.kernel.load_engine.LoadEngine.run_trial]
    G11 --> G12[_fill_trial_buffer]
    G11 --> G13[_wait_for_trial_progress]
    G11 --> G14[_apply_trial_admission]
    G11 --> G15[_complete_trial]
    G11 --> G16[_complete_run]
    G11 --> G17[complete_run_facts]
    G11 --> G18[result_projection]
    G11 --> G19[application.execution.load_executor.result_projection]
  end

  %% ===== 协议与适配层 =====
  subgraph Contracts[数据与协议契约]
    H1[DatasetProvider]
    H2[SelectionCompilation]
    H3[ProtocolProvider]
    H4[FrozenWorkloadCompilation]
    H5[TargetDiagnosticsContract]
    H6[ClientHealthContract]
    H7[HostTelemetryContract]
  end

  %% ===== 收敛与输出 =====
  subgraph Output[输出收敛]
    I1[application.run.benchmark.ResultProcessor]
    I2[application.run.benchmark.ResultProcessor.process]
    I3[application.run.benchmark.ResultProcessor._post_process_projection]
    I4[result-sink]
    I5[reporter]
    I6[exporter]
  end

  %% ===== 关键主链关联 =====
  A4 --> B2
  B8 --> C1
  C8 --> D1
  D3 --> E1
  E1 --> F1
  F1 --> G1
  G4 --> G11
  G11 --> H3
  H3 --> H5
  H3 --> H6
  H3 --> H7
  G1 --> I2
  I2 --> I3
  I3 --> I4
  I3 --> I5
  I3 --> I6

  %% ===== 结果返回 =====
  I4 --> I7[CLI/Web/服务端返回]
  I5 --> I7
  I6 --> I7

  %% ===== TUI / OBSERVE 路径 =====
  A7 --> E2
  A7 --> F1
  A7 --> G1
  A7 --> I2
  A8 --> E5
  A10 --> E6
```

## 说明（按对象）
- `BenchmarkCompilation`：配置编译产物，是执行流程的核心“不可变运行定义”。
- `PluginGraph/RunSnapshot`：将 `PluginDefinition` 解析到运行时图谱与快照。
- `ExecutionPlan`：把数据集、trial 组装、调度、执行输入绑定起来的准备产物。
- `LoadExecutor` 与 `TrialPhaseExecutor`：执行层入口与每个 trial phase 的执行器。
- `LoadEngine.run_trial`：真正执行测试流的内核。
- `ResultProcessor.process`：统一后处理并推动到 reporter/exporter。
