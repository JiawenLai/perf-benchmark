# 日志与调试

```bash
uv run perf-benchmark --debug \
  --log-file /tmp/perf-benchmark/perf.log \
  --log-max-bytes 10485760 \
  --log-backup-count 5 \
  run --config case.toml
```

日志记录生命周期、错误、关联 ID、phase 和诊断信息，不记录 prompt、response 正文、Authorization 或 API key。
