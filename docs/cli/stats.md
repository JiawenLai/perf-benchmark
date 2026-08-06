# stats

```bash
uv run perf-benchmark stats --config case.toml --output dataset-stats.html
uv run perf-benchmark stats --dataset-path data.jsonl \
  --dataset-normalizer openqa --output dataset-stats.html
```

`--max-samples` 限制统计抽样数量；`--no-html` 关闭 HTML 输出。
