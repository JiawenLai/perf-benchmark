# 配置总览

TOML 从上到下描述一次 Run 如何装配。业务路径表示插槽，`kind` 选择该位置的
实现；单实现用 table，有序多实现用 array of tables。

| 配置块 | 作用 |
|---|---|
| `[metadata]` | 记录软硬件环境 |
| `[target]` + `[target.protocol]` | 目标服务和协议；middlewares/observers 是有序插件链 |
| `[dataset]` | 数据生命周期、缓存和内存上限 |
| `[dataset.reader]` / `[dataset.adapter]` / `[[dataset.transforms]]` / `[dataset.builder]` | 物理读取、记录语义、逐条变换、unit 构建 |
| `[selection]` + `[[selection.selectors]]` + `[selection.orderer]` | 选哪些数据、正式数量、多 Trial 分配与发送顺序 |
| `[workload]` | 并发、到达、会话和调度策略 |
| `[trials]` | 单 Trial 或 fixed/adaptive Sweep |
| `[warmup]` | 每个 Trial 的独立预热策略 |
| `[quality]` | goodput、Sweep guard 和容量判定 |
| `[results]` + reporters/exporters/sinks | 必选 SQLite 事实库以及运行后展示、导出、远程投递 |

## 固定主流程

```text
严格配置校验 / Plugin catalog 冻结
  -> 不依赖 target discovery 的 tokenizer 解析（或冻结无 tokenizer 的 prepared facts）
  -> Reader -> Adapter -> Transform* -> Builder -> prepared SQLite
  -> Selector* -> Orderer
  -> Trial Planner -> 精确 warmup/measured Allocation
  -> target model discovery -> server diagnostics probe -> MySQL connectivity check
  -> LoadEngine -> Protocol/Middleware/Observer
  -> canonical SQLite -> Reporter* -> Exporter* -> Result Sink*
```

Reader、Adapter、Transform 和 Builder 逐条或分批处理；Selector、Orderer 和 Allocation 基于
SQLite relation，不在 Python 内存中物化全量数据。所有组件、Trial 和数据分配都在发出
第一个 benchmark target 请求前确定并写入可追溯 manifest。显式配置但本地缺失的 Hub
dataset/tokenizer 可以在准备阶段下载；这是 resource preparation traffic，不是 benchmark
target traffic。固定负载供给不足时会在 model、diagnostics 和 MySQL preflight 前本地失败，
且不会创建 running Run/Trial 事实。

当 auto tokenizer 依赖尚未发现的 model 时，prepare 先在未加载 tokenizer 的情况下冻结
prepared facts。若 Selection/length-pair eligibility 需要 `input_tokens`，系统检查这些 facts：
所有 unit 都已有 `input_tokens` 时可继续精确 allocation；任一 unit 缺失时在 target I/O 前失败，
要求显式配置 model 或 exact local tokenizer。allocation 成功后才 discovery model 并解析
tokenizer。Run manifest 会分别保留 prepare 时实际未使用 tokenizer 的 dataset bindings 与解析后的
effective config，因此不会把延迟解析的 tokenizer 虚报为 prepared snapshot 的依赖。

## 最小配置

```toml
[target]
base_url = "http://127.0.0.1:8000"
model = "your-model"
[target.protocol]
kind = "openai-chat"

[dataset]
path = "data.jsonl"
work_dir = "work"
[dataset.reader]
kind = "jsonl"
[dataset.adapter]
kind = "openai-messages"

[workload]
kind = "fixed-concurrency"
concurrency = 4

[results]
database = "results/run.db"
```

Dataset Adapter 必须显式配置。Reader 可由现有路径后缀/目录严格推导，Builder 可由 workload
capability 推导。其他默认会在运行前展开成真实绑定。

## 校验与覆盖

```bash
uv run perf-benchmark validate --config case.toml
uv run perf-benchmark run --config case.toml --set workload.concurrency=16
uv run perf-benchmark schema --output docs/reference/config-schema.json
```

配置层级为 `TOML < --set < 直接 CLI 参数`。所有模型禁止未知字段；废弃的
`sampling`、`sweep` 和 `output` 顶层路径会在 Pydantic 解析时直接失败并提示
`selection`、`trials` 和 `results`。
