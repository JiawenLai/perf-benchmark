# perf-benchmark

面向 LLM 推理服务的可复现性能测试工具。它把数据集处理、请求调度、协议适配、指标计算和结果存储组织成一条可追溯的流水线，适合从单接口冒烟测试扩展到并发容量、在线 RPS、历史回放和多轮会话测试。

[文档首页](docs/index.md) · [完整示例](docs/examples/README.md) · [配置参考](docs/configuration/overview.md) · [发布与部署](docs/operations/release-packaging.md) · [设计蓝图](bluemap/implementation_blueprint.md)

## 核心能力

- 有界内存：大数据集流式读取，预处理和 selection 使用 SQLite 磁盘快照。
- 可复现：配置、采样策略、随机种子、数据快照和运行事件可追踪。
- 可组合：数据格式、字段适配器、workload、采样、warmup、sweep 和结果目的地独立组合。
- 协议覆盖：OpenAI chat/completions/embeddings/rerank/audio，以及 MindIE、KTS、Mistral 变体。
- 双架构交付：0.4.0 提供 `linux/amd64` 和 `linux/arm64` Docker/Helm 制品。

## 流程概览

```mermaid
flowchart LR
    A[数据集源] --> B[Reader]
    B --> C[Normalizer / Recipe]
    C --> D[Prepared SQLite]
    D --> E[Sampling / Selection]
    E --> F[Workload Scheduler]
    F --> G[Protocol Client]
    G --> H[推理服务]
    F --> I[请求与事件事实]
    H --> I
    I --> J[SQLite 报告]
    I --> K[可选远端 Sink]
```

`validate` 先校验配置；`run` 依次完成模型预检、数据集 prepare/cache、selection、打流和结果落盘。运行时读取冻结的 prepared 数据和 selection，不会因为数据集总量增长而线性增加内存占用。

## 灵活性

```mermaid
flowchart TD
    C[Canonical TOML + CLI --set] --> D[Dataset]
    C --> W[Workload]
    C --> O[Output]
    D --> D1[jsonl / csv / parquet / arrow / xlsx]
    D --> D2[directory / HuggingFace / synthetic-token]
    D --> D3[adapter + recipe]
    W --> W1[fixed-concurrency]
    W --> W2[request-rate / historical-replay]
    W --> W3[fixed-active-sessions / session-request-rate]
    W --> W4[sweep / warmup / quality]
    O --> O1[本地 SQLite]
    O --> O2[可选远端同步]
```

同一份数据可以通过不同 selector/orderer 复用；同一份 workload 可以切换协议或目标服务。详细字段和约束见[配置文档](docs/configuration/overview.md)。

## 快速开始

要求 Python 3.10+，推荐使用 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync
```

准备一个 OpenAI messages 格式的 `data.jsonl`：

```json
{"id":"request-1","messages":[{"role":"user","content":"Explain TCP slow start."}]}
```

创建 `case.toml`，然后校验并运行：

```bash
uv run perf-benchmark validate --config case.toml
uv run perf-benchmark run --config case.toml
```

最小配置示例和所有 workload 变体见[完整示例目录](docs/examples/README.md)。

## 文档导航

| 目标 | 入口 |
| --- | --- |
| 配置字段与模式 | [配置总览](docs/configuration/overview.md) · [模式文档](docs/modes/) |
| 数据集读取与扩展 | [数据集文档](docs/datasets/) · [开发者扩展指南](docs/datasets/extending.md) |
| 指标、导出与存储 | [报告文档](docs/reports/) · [运维文档](docs/operations/) |
| Docker/Helm 部署 | [发布与部署](docs/operations/release-packaging.md) |
| 架构约束与迁移边界 | [bluemap](bluemap/) |

## Docker 与 Helm

```bash
./pack.sh
```

`linux/amd64` 对应 64 位 Intel/AMD，`linux/arm64` 对应 ARM64。镜像加载、节点选择、PVC 和 `kubectl exec` 示例见[发布文档](docs/operations/release-packaging.md)。

## 开发与验证

```bash
uv run pytest -q
uv run ruff check perf_benchmark tests
uv run python -m compileall -q perf_benchmark
uv lock --check
```

项目目录职责、依赖边界和架构约束见 [`AGENTS.md`](AGENTS.md) 与 [`docs/concepts/package-layout.md`](docs/concepts/package-layout.md)。
