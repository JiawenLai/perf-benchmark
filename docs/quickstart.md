# 快速开始

## 1. 安装

```bash
uv sync
```

可选能力：

```bash
uv sync --extra datasets       # XLSX、Parquet、Arrow
uv sync --extra tokenizers     # HuggingFace tokenizer
uv sync --extra huggingface    # HuggingFace datasets
uv sync --extra mysql          # 当前远端同步实现
```

## 2. 准备数据

`data.jsonl`：

```json
{"id":"request-1","messages":[{"role":"user","content":"Explain TCP slow start."}]}
```

## 3. 创建配置

```toml
[target]
base_url = "http://127.0.0.1:8000"
endpoint = "/v1/chat/completions"
model = "your-model"
protocol = "openai-chat"
stream = true

[dataset]
path = "data.jsonl"
format = "jsonl"
adapter = "openai-messages"
builder = "independent"
work_dir = "work"

[workload]
kind = "fixed-concurrency"
concurrency = 4

[output]
result_db = "results/run.db"
```

## 4. 校验和运行

```bash
uv run perf-benchmark validate --config case.toml
uv run perf-benchmark run --config case.toml
```

临时覆盖配置：

```bash
uv run perf-benchmark run --config case.toml \
  --set workload.concurrency=8 \
  --set target.stream=false
```

`path`、`work_dir` 和 `result_db` 相对配置文件目录解析。API key 通过 `target.api_key` 提供，不应提交到 Git。
