# perf-benchmark

`perf-benchmark` 是一个面向 LLM 推理服务的性能测试工具。它把数据集读取、规范化、采样、打流、协议适配和结果持久化放在一条可验证的主流程中，支持大数据集流式处理和有界内存运行。

用户文档入口见 [`docs/index.md`](docs/index.md)。可直接复制修改的完整配置示例见 [`examples/README.md`](examples/README.md)；示例按 workload、数据集/协议、sampling、sweep/quality、输出/metadata 和完整测试场景分类，并由测试自动校验配置结构。

当前重构的设计规范见：

- [`bluemap/implementation_blueprint.md`](bluemap/implementation_blueprint.md)：实现蓝图和验收门禁
- [`bluemap/dataset_sampling_scheduling_design.md`](bluemap/dataset_sampling_scheduling_design.md)：数据、采样、调度和扩展点设计
- [`bluemap/functional_coverage_matrix.md`](bluemap/functional_coverage_matrix.md)：功能迁移和测试证据
- [`bluemap/coverage_audit.md`](bluemap/coverage_audit.md)：旧版逐项覆盖结论
- [`bluemap/blueprint_conformance.md`](bluemap/blueprint_conformance.md)：架构和代码量门禁
- [`bluemap/migration_decisions.md`](bluemap/migration_decisions.md)：明确退休项及迁移方式

## 特性

- 流式读取 JSON/JSONL、CSV、XLSX、Parquet、Arrow、目录和 HuggingFace 数据集
- conversation/user 分组、稳定时间排序、idle-gap 会话切分
- 全量、首段、随机无放回、按用户/分组配额采样，以及 preserve、历史时间和随机排序
- 在磁盘 selection 阶段按输入/输出 token 长度上下界过滤，过滤后再执行配额、随机和排序
- static sweep 可用 `sweep.length_pairs = [[input_tokens, output_tokens], ...]` 为每个长度组合建立独立 selection/trial
- 闭环固定并发、开环固定 RPS、确定性/Poisson/Gamma 到达、历史时间回放
- 固定 active sessions、session RPS、think time、会话准入和 append-actual-output 上下文
- OpenAI chat/completions、embeddings、rerank、audio，以及 MindIE/KTS/Mistral 变体
- SQLite 磁盘快照、选择结果和事件结果存储；不会把整个数据集加载到内存
- CLI、TOML 配置、`--set path=value` 覆盖、旧版 CLI/TOML 兼容翻译和 schema 导出
- warmup 支持固定请求数或按 trial selection 比例（`warmup.ratio`）

## 安装

要求 Python 3.10 或更高版本。推荐使用 [uv](https://docs.astral.sh/uv/) 管理虚拟环境、依赖和锁文件：

```bash
uv sync
```

`uv sync` 会创建项目虚拟环境并安装锁定依赖和开发测试组。需要额外数据集能力时按需安装：

```bash
# XLSX、Parquet、Arrow
uv sync --extra datasets

# 内置/本地 tokenizer 或远程 HuggingFace datasets
uv sync --extra tokenizers --extra huggingface

# MySQL 结果同步
uv sync --extra mysql
```

也可以一次安装所有可选能力，但会引入较大的 ML 依赖：

```bash
uv sync --all-extras
```

不要手工修改 `uv.lock`。更新依赖后使用 `uv lock`，并将 `pyproject.toml` 和 `uv.lock` 一起提交。

## 快速运行

准备一个 OpenAI messages 格式的 JSONL 文件，例如 `data.jsonl`：

```json
{"id":"request-1","messages":[{"role":"user","content":"Explain TCP slow start."}]}
```

创建 `case.toml`：

```toml
[target]
base_url = "http://127.0.0.1:8000"
endpoint = "/v1/chat/completions"
# 可省略；Run 会在加载数据集前调用 /v1/models，并冻结返回的第一个模型。
model = "your-model"
protocol = "openai-chat"
api_key = ""
stream = true

[dataset]
path = "data.jsonl"
format = "jsonl"
adapter = "openai-messages"
work_dir = "work"
memory_budget_mb = 512
ingest_batch_rows = 500
prefetch_units = 256
prefetch_bytes = 67108864

[workload]
kind = "fixed-concurrency"
concurrency = 4

[output]
result_db = "results/run.db"
console = true
# 默认保留本地 SQLite；配置 mysql 后默认同时推送远端
save_local = true
# 可选：false 时只保留本地，不推送远端
# push_remote = false

[output.remote]
host = "mysql.example"
port = 3306
user = "benchmark"
password = "..."
database = "perf"
```

结果目的地由 `[output]` 独立控制：`save_local=true` 保存本地 SQLite，`push_remote=false`
关闭远端推送；配置远端 sink 后，`push_remote` 默认开启，因此默认行为是“本地保存 +
远端 MySQL 推送”。`save_local=false` 时仍会使用 `result_db` 作为运行期间的临时事实库，
压测完成并确认 MySQL 推送成功后删除该 SQLite；远端连通性会在开始压测前检查，检查或推送
失败时保留临时库以便排查和重试。至少必须启用一个目的地。

启动顺序固定为“模型服务预检与模型解析 → 数据集 prepare/缓存命中 → selection → Run”。
显式配置模型时，`/v1/models` 只承担连通性检查；兼容服务未实现该接口而返回
404/405 时继续使用显式模型。省略模型时必须成功返回至少一个 model ID；返回多个时
保持旧 CLI 兼容，选择服务列表中的第一个并记录 warning，最终模型会写入 effective
config 和 Run manifest。

先校验配置，再执行压测：

```bash
uv run perf-benchmark validate --config case.toml
uv run perf-benchmark run --config case.toml
```

排查真实服务链路时可在子命令前加 `--debug`。日志记录 dataset prepare/cache、
typed event、phase 和 request/session 关联 ID，不记录 prompt、响应正文或密钥：

```bash
uv run perf-benchmark --debug run --config case.toml
```

命令行覆盖不需要复制配置文件：

```bash
uv run perf-benchmark run \
  --config case.toml \
  --set workload.concurrency=8 \
  --set target.stream=false
```

`path`、`work_dir` 和 `result_db` 相对配置文件所在目录解析。API key 目前通过 TOML 的 `target.api_key` 提供；不要把真实密钥提交到 Git。

## CLI

```text
perf-benchmark run      --config CASE.toml [--set PATH=VALUE ...]
perf-benchmark validate --config CASE.toml [--set PATH=VALUE ...]
perf-benchmark export   --db RESULT.db --trial-id TRIAL --format csv|xlsx|html --output FILE
perf-benchmark export   --db RESULT.db --run-ids RUN_A,RUN_B --format csv|html --output FILE
perf-benchmark export   --db RESULT.db --run-id RUN_ID --format html --output FILE
perf-benchmark stats    --config CASE.toml [--output stats.html] [--max-samples N]
perf-benchmark stats    --dataset-path DATA --dataset-adapter openqa --output stats.html
perf-benchmark normalize --config CASE.toml --output normalized.jsonl
perf-benchmark convert-longbench --input-dir DATA --templates TEMPLATES.json --output OUT.jsonl
perf-benchmark convert-zhuge-loogle --input-dir DATA --output OUT.jsonl [--deduplicate]
perf-benchmark sync-remote --db-file RESULT.db
perf-benchmark run-plan --file experiments.json [--dry-run]
perf-benchmark schema   [--output schema.json]
```

CLI 只接受 canonical 子命令和 typed TOML 配置；Run ID 由系统生成，不能从 metadata 或命令行传入。

## 工作负载模式

| `workload.kind` | 适用场景 |
|---|---|
| `fixed-concurrency` | 闭环固定并发；可设置有限 `duration_s` |
| `request-rate` | 开环固定 RPS；支持 deterministic、Poisson、Gamma 到达 |
| `historical-replay` | 按数据中的历史时间间隔回放 |
| `fixed-active-sessions` | 固定活跃会话数，多轮请求和 think time |
| `session-request-rate` | 会话感知的固定 RPS、准入和 READY 调度 |

`append-actual-output` context 可通过 `max_bytes` 冻结每会话内存上界，默认 64 MiB；超限时该会话失败且不会留下半追加上下文。
会话 workload 的 `error_policy` 支持 `end-session`、`retry-turn`、`skip-turn` 和 `abort-trial`；`retry-turn` 的 `max_turn_retries` 是有界且可复现的。

数据层的 `selector`、`orderer` 和 runtime 的 arrival/controller 是独立配置：随机选择数据不等于随机发送时间，时间回放也不会把所有数据一次性读入内存。

并发 sweep 使用 `[sweep]` 配置；`length_pairs` 会按每个 `(input_tokens, output_tokens)` 建立独立的磁盘 selection，避免不同长度 trial 互相污染。`search_method = "binary" | "interpolated"` 只表示容量搜索算法；`concurrency_tolerance` 表示整数并发精度，`threshold_tolerance_pct` 默认 5%，对延迟上限按 `threshold × 1.05` 放宽，对吞吐下限按 `threshold × 0.95` 放宽。`quality.capacity` 支持 TTFT、TPOT、E2E、decode throughput 和整体吞吐的 mean/P50/P90/P95/P99 多条件组合，使用 `capacity_logic = "all" | "any"`；`quality.sweep_guard` 独立控制超过健康上界后是否继续探测。

分位数方向按指标健康方向解释：TTFT、TPOT、E2E 升序计算 P90/P95/P99；decode throughput 降序计算 P90/P95/P99，因此分别等价于常规升序分布的 P10/P5/P1。该方向映射由 results query/model 统一完成，容量判定和报告不各自重复实现。

运行级自定义标签放在 `[metadata]` 中，例如环境和负责人。每个 Run 的 `run_id` 是唯一、可查询且由系统自动生成的标识；配置和 metadata 都不能指定它。可直接按 Run 导出完整历史 Trial HTML；认证密钥仍会在 effective config 和报告中脱敏。

调试运行可同时写入终端和轮转日志：

```bash
uv run perf-benchmark --debug --log-file /tmp/perf-benchmark/perf.log \
  --log-max-bytes 10485760 --log-backup-count 5 run --config case.toml
```

结果库是 SQLite 3（当前 schema version 9）。`.db` 文件包含 runs/trials、request_results、session_results、metric_points 事实/聚合表，以及 result_outbox、post_process_results 和 schema_info 运维表；config、manifest、diagnostics 和 selection 使用 JSON 文本列。ITL 按请求保存为一个 `itl_ns_json` 列表；原始 `token_offsets_json` 是过程数据，新写入不会持久化它。`metric_samples` 只在 trial 运行期间作为派生计算缓存，完成后写入带 `formula_version` 的 `metric_points` 并删除。统计摘要同时提供完整均值、去除最低和最高各 10% 样本后的截尾均值、decode 逐请求算术平均和 `1000 / mean(TPOT_ms)` 调和口径。

## 内存和数据生命周期

数据准备分为 reader、normalizer、builder、prepared snapshot 和 selection 五个阶段：

1. reader 按 batch 或迭代器读取源文件；JSON array/object 使用增量解析。
2. normalizer 和 builder 将规范化请求、会话和排序结果写入 SQLite 工作库。
3. sampling 只在 selection DB 中保存 workload unit ID 和 rank。
4. runtime cursor 按 rank 窗口读取，prefetch 同时受 `prefetch_units` 和 `prefetch_bytes` 限制。

因此内存主要受 ingest batch、prefetch、active sessions 和 in-flight requests 影响，而不随数据集总行数线性增长。`cache_policy = "run-scoped"` 可在运行结束后删除 prepared snapshot；`max_work_db_bytes` 可限制工作库占用。

## 测试和质量门禁

普通回归测试：

```bash
uv run pytest -q
```

运行大数据内存阶梯（100k/1m/2m）：

```bash
PERF_RUN_LARGE_DATA_TESTS=1 uv run pytest -q \
  tests/test_dataset_memory.py::test_preparation_rss_is_flat_across_large_data_staircase -s
```

运行真实 Ollama 模型服务 E2E（测试自动启动隔离容器、拉取最小模型、等待就绪并清理容器/卷）：

```bash
uv run pytest -q tests/e2e -s
```

拉取模型需要代理时可设置 `PERF_OLLAMA_HTTP_PROXY` 和 `PERF_OLLAMA_HTTPS_PROXY`；本机已有 Ollama 命名卷时，可用 `PERF_OLLAMA_SEED_VOLUME` 只读复制模型缓存到临时卷，不修改原服务。默认模型是约 1 GB 的 `qwen3.5:0.8b`（多模态与 rerank 适配器后端）、45 MB 的 `all-minilm`（embedding）和约 2.3 GB 的 `gabegoodhart/granite4.1-speech:2b`（audio）；4 条 E2E 默认全部执行，任何模型拉取、加载、请求或清理失败都会直接使测试失败。44 MB 的旧 `whisper-tiny` 封装在 Ollama 0.32.1 中无法加载，不作为假的通过后端。Ollama 当前没有原生 rerank 端点，对应用例明确验证“rerank 协议适配器 → Ollama chat 后端”链路，不冒充原生 rerank 能力。

提交前建议同时执行：

```bash
uv lock --check
uv run python -m compileall -q perf_benchmark
uv run pytest -q tests/test_import_boundaries.py tests/test_code_size_gates.py \
  tests/test_client_overhead.py
git diff --check
```

## uv 开发流程

```bash
# 同步锁文件中的依赖
uv sync

# 增加运行时依赖或开发依赖
uv add package-name
uv add --dev tool-name

# 更新依赖锁定版本
uv lock

# 在干净环境中严格按锁文件同步
uv sync --locked

# 执行项目命令，避免依赖当前 shell 的 Python
uv run perf-benchmark --help
uv run pytest -q
```

生产部署只需要项目运行时依赖；测试工具通过 `dev` dependency group 管理。可选能力使用 extras 管理。
`tokenizers` extra 用于加载随 Python wheel 和双架构 Docker 镜像发布的离线 tokenizer 资源；
运行时不会按模型 ID 从 HuggingFace 静默下载。

## 项目结构

```text
perf_benchmark/
  application/ composition root, sweep, warmup and tuning use cases
  config/      typed TOML schema and canonical validation
  core/        domain models, events and diagnostics
  datasets/    streaming readers, normalization, building and sampling
  engine/      controllers, session lifecycle and request execution
  protocols/   protocol payloads, clients and decoders
  results/     SQLite facts, metrics, exports and post-run sync
  cli.py
bluemap/       normative design and migration evidence
docs/          user-facing documentation and GitHub Pages source
tests/         contract, integration and memory-boundary tests
```

## 许可证和状态

该仓库当前是原性能测试工具的重构开发版本。发布、许可证和兼容性策略以项目维护者后续声明为准。
