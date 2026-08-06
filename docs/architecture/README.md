# 当前实现流程图索引

本文档集描述 `perf-benchmark` 当前 canonical 实现中所有外部可达工作流、跨模块数据流和关键
状态机。覆盖基线为 2026-08-04，代码是最终事实来源；`bluemap/` 中的历史方案和验收材料用于解释
设计约束，不替代这里的当前实现图。

“所有流程”在这里指：CLI 可以触发的流程、`application` 组合根编排的流程、运行热路径、持久化与
后处理流程，以及会影响可复现性或有界内存的状态转换。纯计算 helper、简单字段转换和 renderer
内部排版不逐函数作图。

## 阅读顺序

1. [系统总览](01-system-overview.md)：先看端到端主链、分层依赖、制品谱系和线程边界。
2. [CLI、配置与组件冻结](02-cli-config-and-components.md)：命令分发、覆盖优先级和 Plugin graph。
3. [数据准备](03-dataset-preparation.md)：数据源、tokenizer、缓存、流式 staging 和原子发布。
4. [Selection 与 Trial 规划](04-selection-and-trial-planning.md)：磁盘选择链、allocation、fixed/adaptive sweep。
5. [Run 与 Trial phase](05-run-and-phase-execution.md)：模型预检、resume、warmup、measured 和 cleanup。
6. [统一 LoadEngine](06-load-engine.md)：确定性 async loop、五种 workload、Session、retry 和 drain。
7. [协议与 HTTP](07-protocols-and-http.md)：协议绑定、请求编码、中间件、流式/非流式解码。
8. [结果、报告与后处理](08-results-and-post-processing.md)：事实摄取、projection、export、sync、reproject。
9. [辅助命令](09-offline-commands.md)：stats、generation profile、run-plan 和 comparison discovery。

## 时序图（单独阅读）

1. [整体 Run 时序](10-sequence-overview.md)：只保留跨层参与者，适合先建立全局时间线。
2. [准备与规划时序](11-sequence-preparation.md)：配置、组件、tokenizer、prepared、Selection、allocation。
3. [运行与协议时序](12-sequence-runtime-and-protocols.md)：phase、Feed、LoadEngine、Session、HTTP。
4. [结果与后处理时序](13-sequence-results-and-post-processing.md)：事实摄取、projection、export、sync、reproject。

## 图例

```mermaid
flowchart LR
    CALLER["调用方"] -->|同步或 await 调用| CALLEE["被调用模块"]
    CALLEE -.->|事件、只读查询或后处理| STORE[("持久化制品")]
    DECISION{"条件"} -->|是| SUCCESS["继续"]
    DECISION -->|否| FAILURE["显式失败"]
```

- 圆柱节点表示 SQLite、文件或远端持久化制品。
- 实线表示控制流或主数据流；虚线表示事件、只读查询、诊断或后处理投影。
- `freeze`、`read-only`、`bounded` 和 `atomic` 是运行约束，不是展示性标签。
- 图中符号名称均可在相邻的“源码锚点”中找到 canonical 实现。

## Canonical package 覆盖

| Package | 流程图入口 |
|---|---|
| `cli` | [CLI 分发](02-cli-config-and-components.md)、[辅助命令](09-offline-commands.md) |
| `config` | [配置合并与严格校验](02-cli-config-and-components.md) |
| `core` | [制品谱系](01-system-overview.md)、[Request/Session 状态](06-load-engine.md) |
| `application` | [组件冻结](02-cli-config-and-components.md)、[Trial 规划](04-selection-and-trial-planning.md)、[phase 编排](05-run-and-phase-execution.md) |
| `datasets/io`、`adapters`、`recipes`、`pipeline`、`tokenization` | [数据准备](03-dataset-preparation.md)、[Selection](04-selection-and-trial-planning.md) |
| `engine` | [统一 LoadEngine](06-load-engine.md) |
| `protocols` | [协议与 HTTP](07-protocols-and-http.md) |
| `results` | [事实、projection、报告与后处理](08-results-and-post-processing.md) |
| `generation` | [generation profile](09-offline-commands.md) |

## 维护规则

- 新增 CLI 子命令、Plugin slot、workload、协议或持久化事实时，同一变更必须更新对应图。
- 图只描述 canonical 模块；不得把兼容入口画成新的核心实现。
- prepared snapshot、Selection、Trial allocation、component graph 和公式版本的 identity 变化必须在图中
  保留冻结点。
- 如果实现和图不一致，应先以测试和代码确认现状，再更新图或记录 ADR；不得用图掩盖实现偏差。
