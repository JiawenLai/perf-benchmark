# 配置总览

顶层配置由 `metadata`、`target`、`dataset`、`sampling`、`workload`、`sweep`、`warmup`、`quality` 和 `output` 组成。

```toml
[metadata]
environment = "staging"

[target]
base_url = "http://127.0.0.1:8000"
protocol = "openai-chat"

[dataset]
path = "data.jsonl"
format = "jsonl"
adapter = "openai-messages"
work_dir = "work"

[sampling]
selector = "all"
orderer = "preserve"

[workload]
kind = "fixed-concurrency"
concurrency = 4

[output]
result_db = "results/run.db"
```

所有模型均为严格模型，未知字段会报错。使用 `perf-benchmark schema` 可以导出 JSON Schema：

```bash
uv run perf-benchmark schema --output docs/reference/config-schema.json
```

字段详情：

- [Target](target.md)
- [Dataset](dataset.md)
- [Sampling](sampling.md)
- [Workload](workload.md)
- [Session 参数](sessions.md)
- [Sweep、Warmup、Quality](sweep-warmup-quality.md)
- [Output 和远端保存](output.md)
