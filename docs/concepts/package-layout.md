# Python 包目录与依赖边界

代码按运行职责组织，而不是按历史脚本名称平铺：

```text
perf_benchmark/
  cli/            命令解析、直接参数映射、控制台入口和子命令适配
  application/    composition root 与跨模块 use case 编排
  config/         配置模型、TOML/CLI 合并、校验和 Schema
  core/           纯领域模型、事件和运行时 DTO
  datasets/       数据读取、标准化、构建、采样和有界游标
  engine/         调度器、session 状态机和请求执行
  protocols/      协议编码/解码、HTTP transport/client
  results/        事实存储、指标、查询、报告、导出和远端同步
```

主要依赖方向：

```text
cli -> application/config/datasets/results
application -> config/datasets/engine/protocols/results
engine -> core/protocol interfaces
datasets -> core
protocols -> core
results -> core
core -> Python 标准库
```

`application` 是 composition root。`engine` 不创建 SQLite/MySQL repository，也不渲染
Rich/HTML 报告；`core` 不读取文件、不解析 CLI、不连接网络或数据库。

## 当前主要 module 与 seam

| 职责 | canonical module | 主要 interface |
|---|---|---|
| Run 装配 | `application` | `run_benchmark(...)` |
| Trial 计划与分配 | `application.trial_assembly` | `prepare_trial_run(...)`、`PreparedTrial` |
| 调度解析 | `application.scheduling` | `resolve_scheduling_resolution(...)`、`resolve_trial_input(...)` |
| Trial 阶段生命周期 | `application.phase_execution` | `TrialPhaseExecutor.execute(...)` |
| 运行数据供给 | `datasets.pipeline.feed` | async `WorkloadFeed` |
| 唯一调度循环 | `engine.load_engine` | `LoadEngine.run_trial(...)` |
| 运行时状态 | `engine.runtime_state` | engine 内部状态意图与 immutable snapshot |
| 事实摄取 | `results.ingestion` | `PersistedFactIngestion` |
| Trial 投影 | `results.projection` | `TrialProjection.project(...)` |
| Run 投影 | `results.run_projection` | `complete_run_projection(...)` |
| 后处理事实 | `results.post_process` | `PostProcessExecutions` |

调用方和测试应穿过这些 interface 验证行为，不读取 runtime collection、SQLite 私有查询或
application 内部编排步骤。

## datasets 内部结构

```text
datasets/
  adapters/       通用源 schema -> NormalizedRequest
  recipes/        部分公开 normalizer 内部复用的字段 mapper/会话转换
  io/             文件/目录/HuggingFace/合成数据 reader
  pipeline/       prepare、builder、selection/allocation、cursor、work store、serde
  tokenization/   tokenizer repository 与 token counter
```

这几个扩展点互相分离：新增物理格式实现 Reader 并注册 format；新增记录
语义实现 Record Normalizer 并注册 capability。公开数据集 normalizer 可在 `recipes` 复用 mapper，
但 recipe 不是公开配置层，也无需修改 builder、selection 或 engine。

`compat/` 目录和旧调度模块已删除。export、generation-profile 和 console runner 的参数解析/命令编排
都位于 `cli.commands`；results 只拥有事实、查询、renderer 和 export execution。模型 preflight 属于
application 的运行前准备，不占用 protocol encode/decode/transport 模块。

## 内置资源目录

根目录 `repository/` 保存随项目发布的内置 tokenizer 和可选 TXT corpus，使代码包与大体积资源分离。源码和 Docker 直接使用该目录；wheel 通过 setuptools data-files 安装到环境的 `repository/`，运行时定位器依次检查显式环境变量、源码根目录和安装环境目录。

该目录不是结果层的 repository，也不是用户数据集存放目录。用户数据通过 `dataset.path` 指向包外文件/目录；显式 tokenizer 通过 `[dataset.tokenizer] path` 或 `PERF_TOKENIZER_REPOSITORY` 覆盖。

当前模块深度、代码量门禁和未收口风险见[当前架构状态](architecture-status.md)。
