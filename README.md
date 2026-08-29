# perf-benchmark

```text
░█████████  ░██████████ ░█████████  ░██████████        ░████████   ░██████████ ░███    ░██   ░██████  ░██     ░██ ░███     ░███    ░███    ░█████████  ░██     ░██
░██     ░██ ░██         ░██     ░██ ░██                ░██    ░██  ░██         ░████   ░██  ░██   ░██ ░██     ░██ ░████   ░████   ░██░██   ░██     ░██ ░██    ░██
░██     ░██ ░██         ░██     ░██ ░██                ░██    ░██  ░██         ░██░██  ░██ ░██        ░██     ░██ ░██░██ ░██░██  ░██  ░██  ░██     ░██ ░██   ░██
░█████████  ░█████████  ░█████████  ░█████████ ░██████ ░████████   ░█████████  ░██ ░██ ░██ ░██        ░██████████ ░██ ░████ ░██ ░█████████ ░█████████  ░███████
░██         ░██         ░██   ░██   ░██                ░██     ░██ ░██         ░██  ░██░██ ░██        ░██     ░██ ░██  ░██  ░██ ░██    ░██ ░██   ░██   ░██   ░██
░██         ░██         ░██    ░██  ░██                ░██     ░██ ░██         ░██   ░████  ░██   ░██ ░██     ░██ ░██       ░██ ░██    ░██ ░██    ░██  ░██    ░██
░██         ░██████████ ░██     ░██ ░██                ░█████████  ░██████████ ░██    ░███   ░██████  ░██     ░██ ░██       ░██ ░██    ░██ ░██     ░██ ░██     ░██
```

面向大模型和 AI 网关的有界内存负载测试引擎。一次 Run 先编译 Benchmark Definition，再冻结 Prepared Dataset / Selection / Trial Allocation，五种 Trial mode 都进入同一个 `LoadEngine.run_trial(...)`，原始事实写入 SQLite `perf-benchmark-results-v12`。

## 当前能做什么

- **五种负载**：`fixed-concurrency`（closed-loop）、`request-rate`（open-loop）、`historical-replay`、`fixed-active-sessions`、`session-request-rate`。
- **数据**：本地 JSON/JSONL/CSV/XLSX/Parquet/Arrow、目录、Hugging Face / ModelScope，以及 `generated-dataset` 合成。
- **协议**：`openai-chat` / `openai-responses` / completions / embeddings / rerank / audio / multimodal，以及 KTS、Mistral、MindIE。
- **结果**：Logical Request、Attempt、Session、Trial 事实可再投影；导出 HTML/CSV/XLSX；`mysql-result-sink` 走环境变量投递。
- **交互**：`run` 无头执行；`tui` 在 TTY 启动后先打印上方 logo，再引导编译 Definition；`web` 本地控制面；`observe` scrape 进程内 `/metrics`。

## 安装并跑通

Python 3.10+，推荐 [uv](https://docs.astral.sh/uv/)：

```bash
uv sync
uv run perf-benchmark --version
```

`requests.jsonl`：

```jsonl
{"id":"q1","messages":[{"role":"user","content":"用一句话解释什么是吞吐量"}]}
{"id":"q2","messages":[{"role":"user","content":"用一句话解释什么是延迟"}]}
```

`case.yaml`（相对路径相对该文件；鉴权只走环境变量）：

```yaml
benchmark:
  seed: 2024
  fact_store:
    database: results/demo.db
plugins:
  - name: demo-corpus
    plugin: openai-messages-dataset
    config:
      path: requests.jsonl
      work_dir: work/demo
  - name: demo-selection
    plugin: selection
  - name: demo-load
    plugin: fixed-concurrency
    config:
      concurrency: 4
      measured_candidates_count: 100
      warmup:
        kind: disabled
  - name: demo-api
    plugin: openai-chat
    config:
      base_url: http://127.0.0.1:8000
      model: your-model
      endpoint: /v1/chat/completions
      stream: true
  - name: demo-html
    plugin: html-exporter
    config:
      output: results/demo.html
```

```bash
export PERF_TARGET_API_KEY='your-api-key'
uv run perf-benchmark run --config case.yaml
uv run perf-benchmark tui --config case.yaml
uv run perf-benchmark export --db results/demo.db --run-id RUN_ID --format html --output results/copy.html
```

每份 Definition 必须恰好一个 dataset、selection、workload、protocol Plugin instance。字段目录：`uv run perf-benchmark run --help-config`。

## 命令

`perf-benchmark {run,stats,export,sync,observe,web,tui}`。`run` 与 `tui` 共用合同路径 Direct CLI（`--workload.concurrency=32` 这类 YAML 字面量）。Docker / Helm 见 [运行与部署](docs/operations.md)。

## 文档

| 目标 | 入口 |
| --- | --- |
| 第一次运行 | [快速开始](docs/quickstart.md) |
| 已实现能力 | [功能清单](docs/features.md) |
| 分层与 Run 生命周期 | [架构](docs/architecture.md) |
| YAML、`--set`、Direct CLI | [配置](docs/configuration.md) |
| 数据形状与准备 | [数据集](docs/datasets.md) |
| 命令与退出码 | [CLI](docs/cli.md) |
| SQLite 事实与导出 | [结果](docs/results.md) |
| Web、日志、镜像、Helm | [运行与部署](docs/operations.md) |
| 互斥组合示例 | [examples/](docs/examples/README.md) |

## 开发

```bash
uv run pytest -q
uv run ruff check perf_benchmark tests
uv run python -m compileall -q perf_benchmark
uv lock --check
```

版本在 `pyproject.toml`，当前 `0.4.0`。不要提交 API key、密码、请求正文或结果数据库。
