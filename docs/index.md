# perf-benchmark 文档

`perf-benchmark` 是一个面向 LLM 推理服务的性能测试工具，覆盖数据准备、可复现 selection、
有界异步调度、协议适配、事实持久化和报告导出。

## 开始使用

- [快速开始](quickstart.md)
- [配置总览](configuration/overview.md)
- [CLI 命令参考](cli/command-reference.md)
- [完整配置示例目录](examples/README.md)

## 配置与运行模式

- 配置：[Target](configuration/target.md)、[Dataset](configuration/dataset.md)、
  [Selection](configuration/sampling.md)、[Session](configuration/sessions.md)、
  [Trials/Warmup/Quality](configuration/sweep-warmup-quality.md)、
  [Results](configuration/output.md)、[Metadata](configuration/metadata.md)
- 模式：[固定并发](modes/fixed-concurrency.md)、[固定请求率](modes/request-rate.md)、
  [历史回放](modes/historical-replay.md)、[固定活跃会话](modes/fixed-active-sessions.md)、
  [会话请求率](modes/session-request-rate.md)

## 数据集与报告

- 数据集：[格式](datasets/formats.md)、[Record Normalizer](datasets/normalizers.md)、
  [公开数据集 mapper](datasets/recipes.md)、[合成数据生成](datasets/synthetic-generation.md)、
  [扩展 Dataset Loading Chain](datasets/extending.md)
- 结果：[指标与报告](reports/metrics.md)、[SQLite schema](reports/sqlite-schema.md)、
  [导出格式](reports/export-formats.md)、[本地与远端保存](operations/storage.md)

## 运维与架构

- 运维：[日志](operations/logging.md)、[内存与数据生命周期](operations/memory-and-dataset-lifecycle.md)、
  [故障排查](operations/troubleshooting.md)、[E2E Docker 模型服务](operations/e2e-docker-model-service.md)、
  [双架构镜像与 Helm 发布](operations/release-packaging.md)
- 架构：[当前架构状态](concepts/architecture-status.md)、
  [当前实现流程图](architecture/README.md)、
  [整体与细节时序图](architecture/10-sequence-overview.md)、
  [包目录与依赖方向](concepts/package-layout.md)、[数据处理流程](concepts/data-flow.md)、
  [统一 Trial 调度](concepts/scheduling-model.md)、[结果生命周期](concepts/result-lifecycle.md)、
  [领域事实](concepts/run-trial-session-request.md)
- 决策：[ADR-0001](adr/0001-separate-logical-requests-attempts-and-post-processing.md)、
  [ADR-0002](adr/0002-unify-trial-scheduling-in-load-engine.md)

## 文档约定

本文档只描述当前 canonical TOML、CLI、运行时和结果 schema。旧版设计、迁移过程和历史验收
快照保存在 [`../bluemap/`](../bluemap/)；历史快照中的版本号或代码量不能替代当前可执行门禁。

配置示例均应先通过 `validate`，再执行 `run`。文档使用的字段名称以代码中的 `EffectiveConfig` 为准；未知字段会被拒绝。

## 设计依据

- [实施蓝图](../bluemap/implementation_blueprint.md)
- [数据、采样和调度设计](../bluemap/dataset_sampling_scheduling_design.md)
- [架构重构方案](../bluemap/architecture_refactoring_proposal.md)
- [统一 LoadEngine 架构](../bluemap/unified_load_engine_architecture.md)
