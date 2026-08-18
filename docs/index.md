# perf-benchmark 文档

这套文档只描述当前代码已经实现的能力。历史设计、调研和 Agent 工作材料不属于产品文档，统一放在 `.agents/`。

## 阅读入口

| 你要解决的问题 | 文档 |
| --- | --- |
| 第一次运行 | [快速开始](quickstart.md) |
| 现在到底支持什么 | [功能清单](features.md) |
| 系统如何分层和运行 | [架构](architecture.md) |
| YAML 怎么写 | [配置](configuration.md) |
| 命令怎么用 | [CLI](cli.md) |
| 数据怎么进入系统 | [数据集](datasets.md) |
| 指标、数据库和导出 | [结果](results.md) |
| Web、日志、Docker、Helm | [运行与部署](operations.md) |

## 文档边界

- CLI 与配置字段以 `perf-benchmark --help` 和 `perf-benchmark run --help-config` 为准。
- 架构以 `perf_benchmark/` 当前实现和测试为准。
- `.agents/domain/` 保存领域术语与 ADR；`.agents/docs/` 保存概念草稿和调研材料。
- `bluemap/` 是历史设计和验收材料，不作为使用说明。
