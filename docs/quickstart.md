# 快速开始

## 1. 安装

```bash
uv sync
```

可选能力按需安装：`datasets` 支持 XLSX/Parquet/Arrow，`tokenizers` 支持
本地 tokenizer，`huggingface` 支持 HuggingFace 数据集，`mysql` 支持远程结果 sink。

## 2. 准备数据

`data.jsonl`：

```json
{"id":"request-1","messages":[{"role":"user","content":"Explain TCP slow start."}]}
```

## 3. 创建配置

```toml
[target]
base_url = "http://127.0.0.1:8000"
model = "your-model"

[target.protocol]
kind = "openai-chat"
endpoint = "/v1/chat/completions"
stream = true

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

未写 `[selection]` 时选择全部数据并保持顺序；未写 `[trials]` 时执行单个
Trial。独立请求默认使用 1 条、1 并发预热，且该数据不会再进入正式测试。

## 4. 校验和运行

```bash
uv run perf-benchmark validate --config case.toml
uv run perf-benchmark run --config case.toml
```

临时覆盖使用同一配置路径：

```bash
uv run perf-benchmark run --config case.toml \
  --set workload.concurrency=8 \
  --set target.protocol.stream=false
```

`path`、`work_dir`、`database` 和导出路径相对 TOML 所在目录解析。API key 通过
`target.api_key` 提供，不应提交到 Git。
