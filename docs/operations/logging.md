# 日志与调试

设置 `PERF_LOG_DIR` 后，CLI 会在该目录自动保存 `perf-benchmark.log`，同时继续输出到终端。容器镜像和 Helm
默认将它设置为 `/data/logs`。也可以用 `--log-file` 指定单个文件路径；命令行参数优先级更高。

```bash
uv run perf-benchmark --debug \
  --log-file /tmp/perf-benchmark/perf.log \
  --log-max-bytes 10485760 \
  --log-backup-count 5 \
  run --config case.toml
```

日志记录生命周期、错误、关联 ID、phase 和诊断信息，不记录 prompt、response 正文、Authorization 或 API key。
