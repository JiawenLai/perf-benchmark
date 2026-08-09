# CLI 命令参考

```text
perf-benchmark run    [--config CASE.toml] [--set PATH=VALUE ...] [直接参数 ...]
perf-benchmark stats  (--config CASE.toml | --dataset-path DATA ...) [--output stats.html]
perf-benchmark export --db RESULT.db (--trial-id ID | --run-id ID | --run-ids IDS) [导出参数]
perf-benchmark sync   (--db-file RESULT.db | --db-dir DIRECTORY) [--limit N]
perf-benchmark clear-prepared-cache --work-dir WORK_DIR
```

顶层只有 `run`、`stats`、`export`、`sync` 和 `clear-prepared-cache`。命令行只解析一次，不打印启动 Logo。
`--debug`、`--log-file`、`--log-max-bytes` 和 `--log-backup-count` 都写在 subcommand 之后。
`PERF_LOG_DIR` 设置后，默认日志为该目录下的 `perf-benchmark.log`。

`run` 的普通帮助只列出简洁的高频参数；所有非敏感高级字段通过 canonical
`--set PATH=VALUE` 设置，并可用 `run --help-config [SECTION]` 查询。覆盖顺序为
`直接 CLI > 后出现的 --set > TOML > 模型默认值`。

`stats` 输出一个 JSON statistics document，并可同时生成 HTML。`export` 输出包含每个
artifact 的 format、path 和 SHA-256 的 JSON summary。`sync` 输出 attempted/delivered/failed JSON。
`clear-prepared-cache` 输出清理的条目数。
错误只写 stderr。

退出码：`0` 成功，`1` 命令执行或未知错误，`2` 参数/配置/输入无效，`3` benchmark
完成但 qualification 失败，`4` benchmark 未形成有效结果，`130` 用户中断。`3` 和 `4`
只由 `run` 返回。

目标 API key 只从 `PERF_TARGET_API_KEY` 读取。MySQL 使用 `PERF_MYSQL_HOST`、`PERF_MYSQL_PORT`、
`PERF_MYSQL_USER`、`PERF_MYSQL_PASSWORD` 和 `PERF_MYSQL_DB`。这些字段不属于 Benchmark Case。
