# run

```bash
uv run perf-benchmark run --config case.toml
uv run perf-benchmark --debug run --config case.toml
uv run perf-benchmark run --config case.toml --set workload.concurrency=8
```

启动顺序为模型预检与解析、数据集 prepare/cache、selection、Run/Trial。Run ID 由系统生成，不能从 metadata 或 CLI 指定。
