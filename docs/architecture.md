# 架构

`perf-benchmark` 的主线只有四种稳定对象：插件声明 `PluginSpec`、运行实例
`PluginInstance`、归一化样本 `Sample`、已发布语料 `Corpus`。配置和外部格式只存在于边界；
执行阶段不重新解释源数据，也不重新发现插件。

## 端到端数据流

```mermaid
flowchart LR
    A["YAML / CLI / TUI"] --> B["PluginRegistry.create"]
    B --> C["BenchmarkCompilation\n(chassis + PluginInstance)"]
    D["Loader Plugin"] --> E["InputBatch"]
    E --> F["Normalizer"]
    F --> G["Sample"]
    G --> H["CorpusEngine"]
    H --> I["Corpus"]
    C --> P["PluginGraph"]
    C --> J["ExecutionPlan"]
    P --> J
    I --> J
    J --> K["WorkloadFeed"]
    K --> L["LoadEngine.run_trial()"]
    L --> M["Protocol Plugin"]
    L --> N["Persisted Facts"]
    N --> O["Reporter / Exporter / Analyzer Plugin"]
```

这与 nano-vllm 的组织方式相同：稳定数据对象贯穿流水线，每个模块只改变自己负责的状态，
顶层 Engine 负责循环串联。这里 `Sample / Corpus` 对应其 `Sequence / Block` 的角色；
`CorpusEngine` 负责编排准备阶段，`LoadEngine` 负责编排执行阶段。

## 目录与责任

| 目录 | 唯一责任 |
| --- | --- |
| `corpus/` | `InputBatch`、`Normalizer`、`Sample`、`Corpus` 及准备流水线；`records.py` 是规范记录唯一定义处 |
| `plugins/host/` | 插件发现、严格配置校验、实例创建；不包含业务插件 |
| `plugins/<kind>/<name>/` | 一个可拆装插件；`plugin.py` 只注册一个 `PluginSpec` |
| `datasets/preparation/` | Corpus 的 Arrow/Parquet 存储、缓存、路由等后端实现 |
| `application/preparation/` | 把配置、Corpus、selection 装成冻结的 `ExecutionPlan` |
| `engine/` | Logical Request、Attempt、Permit、Session 的调度与状态推进 |
| `protocols/` | HTTP transport 和通用协议运行支撑 |
| `results/` | 事实存储、投影、指标与输出 |
| `application/` | 组合根和生命周期；不定义底层领域对象 |
| `cli/`、`tui/` | 输入与展示；共同调用 Definition compiler 和 Run host |

依赖方向是 `presentation -> application -> domain`。Engine 只能依赖
`plugins.host` 的宿主 API，具体插件互不 import。

## Plugin Host

插件采用 pi 的小注册接口模式：插件包导出 `PLUGIN`，并通过 `register(registry)` 注册不可变
`PluginSpec`。Host 用插件自己的严格 Pydantic model 校验配置，然后一次创建
`PluginInstance`。Definition compiler 只返回 `BenchmarkCompilation(chassis, instances)`，不再展平成
第二套配置对象。没有 Descriptor → Activation → Binding 三阶段，也没有 loader 专用 Catalog。

```text
plugin.py -> PluginSpec(name, kind, config_model, factory, capabilities)
                         |
                  PluginRegistry.create(...)
                         |
                  PluginInstance(provider)
                         |
             BenchmarkCompilation(chassis, instances)
```

新增或删除插件只涉及 `plugins/<kind>/<name>/`。运行图保存已经创建的 instance，因此 Run
开始后不依赖 Registry，也不会因后续安装状态变化。

## 两个 Engine

### CorpusEngine

1. Loader 根据文件后缀或 Hub scheme 产出有界 `InputBatch`。
2. Dataset Plugin 选定的 `Normalizer` 把 batch 转为同一种 `Sample`。
3. `CorpusEngine` 校验顺序和覆盖关系，并原子发布 `Corpus`。
4. selection 和物化层只消费 `Sample`，不认识 JSONL、ShareGPT 或 OpenAI 字段。

### LoadEngine

五种 Trial mode 都进入 `LoadEngine.run_trial()`。Scheduler policy 决定何时准入和处理谁；
`WorkloadFeed` 只提供已冻结候选；Protocol Plugin 只编码请求和解码响应。一次
Logical Request 可以包含多个 Attempt，Permit 表达准入，Session 串行推进 Turn。

## TUI

TUI 与 pi 一样是底座的一个前端，不拥有第二套业务逻辑：补全从统一 Registry 读取
`PluginSpec`，向导生成同一个 Benchmark Definition，运行交给 application Run host，事件再投影为
界面状态。TUI 不直接构造 Loader、Normalizer、scheduler 或 protocol runtime。

## 关键约束与日志

- 配置、PluginGraph、Corpus、selection 和 Trial allocation 在执行前冻结。
- 关键边界记录 `plugin_discovery_*`、`plugin_created`、`corpus_prepare_begin`、
  `corpus_cache_hit`、`corpus_published`、Trial start/complete；不记录 prompt、响应正文和凭据。
- 内存上界由 batch、prefetch、queue、active sessions 和 in-flight 控制。
- 相同输入、配置、seed 与资源身份得到相同的语料和选择顺序。
- SQLite schema `perf-benchmark-results-v12` 是本地唯一结果事实源。

## 主要入口

| 场景 | 文件 |
| --- | --- |
| 插件宿主 | `perf_benchmark/plugins/host/registry.py` |
| Corpus 对象 | `perf_benchmark/corpus/records.py` |
| 归一化边界 | `perf_benchmark/corpus/normalization.py` |
| Corpus 编排 | `perf_benchmark/corpus/engine.py` |
| Definition | `perf_benchmark/config/benchmark_definition.py` |
| Run 编排 | `perf_benchmark/application/run/benchmark.py` |
| 调度引擎 | `perf_benchmark/engine/kernel/load_engine.py` |
| TUI | `perf_benchmark/tui/` |
