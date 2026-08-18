# CLI

```text
perf-benchmark {run,stats,export,sync,web}
```

| 命令 | 作用 | 常用入口 |
| --- | --- | --- |
| `run` | 执行 Benchmark Case | `--config`、`--set`、直接字段参数、`--help-config` |
| `stats` | 查看准备后数据的 token、turn 和 system prompt 分布 | `--config` 或 `--dataset-path` |
| `export` | 从 SQLite 导出结果或多 Run 对比 | `--trial-id`、`--run-id`、`--run-ids` |
| `sync` | 投递未完成的 MySQL outbox | `--db-file` 或 `--db-dir` |
| `web` | 启动本地 Web 控制面 | `--host`、`--port`、`--state-dir` |

## 示例

```bash
uv run perf-benchmark run --config case.yaml
uv run perf-benchmark stats --config case.yaml --output stats.html
uv run perf-benchmark export --db results.db --run-id RUN_ID --format xlsx --output run.xlsx
uv run perf-benchmark sync --db-dir results
uv run perf-benchmark web --host 127.0.0.1 --port 8765
```

所有命令都支持日志参数：`--debug`、`--log-file`、`--log-max-bytes`、`--log-backup-count`。

## 退出码

| 码 | 含义 |
| --- | --- |
| `0` | 成功 |
| `1` | 未分类运行错误 |
| `2` | CLI、YAML 或配置校验错误 |
| `3` | Run 完成，但质量或 sweep qualification 未通过 |
| `4` | 至少一个 Trial 未成功完成 |
| `130` | 用户中断 |

精确参数以当前二进制输出为准：

```bash
uv run perf-benchmark --help
uv run perf-benchmark run --help
uv run perf-benchmark export --help
```
