# validate

`validate` 只加载并校验 effective config，不发送压测请求：

```bash
uv run perf-benchmark validate --config case.toml
uv run perf-benchmark validate --config case.toml --set workload.concurrency=16
```
