# perf-benchmark 文档

`perf-benchmark` 是一个面向 LLM 推理服务的性能测试工具，覆盖数据集准备、采样、打流、协议适配、结果持久化和报告导出。

## 快速入口

- [安装与快速开始](quickstart.md)
- [配置总览](configuration/overview.md)
- [固定并发模式](modes/fixed-concurrency.md)
- [固定请求率模式](modes/request-rate.md)
- [历史回放模式](modes/historical-replay.md)
- [固定活跃会话模式](modes/fixed-active-sessions.md)
- [会话请求率模式](modes/session-request-rate.md)
- [CLI 命令参考](cli/command-reference.md)
- [合成数据生成与数据集画像](datasets/synthetic-generation.md)
- [开发者扩展数据集格式](datasets/extending.md)
- [指标与报告](reports/metrics.md)
- [本地与远端结果保存](operations/storage.md)
- [双架构镜像与 Helm 发布](operations/release-packaging.md)
- [E2E Docker 模型服务](operations/e2e-docker-model-service.md)
- [Python 包目录与依赖边界](concepts/package-layout.md)
- [统一 Trial 调度模型](concepts/scheduling-model.md)
- [ADR-0002：统一 LoadEngine Trial 调度](adr/0002-unify-trial-scheduling-in-load-engine.md)

可直接复制使用的配置示例：

- [完整示例目录](examples/README.md)
- [固定并发](examples/01-workloads/fixed-concurrency-smoke.toml)
- [固定请求率](examples/01-workloads/request-rate-poisson.toml)
- [历史回放](examples/01-workloads/historical-replay.toml)
- [固定活跃会话](examples/01-workloads/fixed-active-sessions-recorded.toml)
- [会话请求率](examples/01-workloads/session-rate-fixed-session-arrival.toml)

## 文档约定

本文档只描述当前 canonical TOML 配置和当前 CLI。旧版设计、重构决策和验收资料保存在 [`../bluemap/`](../bluemap/)。

配置示例均应先通过 `validate`，再执行 `run`。文档使用的字段名称以代码中的 `EffectiveConfig` 为准；未知字段会被拒绝。

## 设计依据

- [实施蓝图](../bluemap/implementation_blueprint.md)
- [数据、采样和调度设计](../bluemap/dataset_sampling_scheduling_design.md)
- [架构重构方案](../bluemap/architecture_refactoring_proposal.md)
