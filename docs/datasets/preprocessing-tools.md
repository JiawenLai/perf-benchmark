# 数据预处理命令

```bash
uv run perf-benchmark normalize --config case.toml --output normalized.jsonl
uv run perf-benchmark convert-longbench --input-dir data --templates templates.json --output out.jsonl
uv run perf-benchmark convert-zhuge-loogle --input-dir data --output out.jsonl --deduplicate
uv run perf-benchmark stats --config case.toml --output stats.html
uv run perf-benchmark profile-generation --config case.toml --output generation-profile.json
```

这些命令用于准备或检查数据，不会替代 `run` 的 selection 和 workload 调度。`profile-generation` 生成的 profile 可被 `synthetic-token` manifest 引用，详见[合成数据生成](synthetic-generation.md)。
