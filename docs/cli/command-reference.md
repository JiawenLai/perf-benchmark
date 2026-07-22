# CLI 命令参考

```text
perf-benchmark run      --config CASE.toml [--set PATH=VALUE ...]
perf-benchmark validate --config CASE.toml [--set PATH=VALUE ...]
perf-benchmark export   --db RESULT.db --trial-id TRIAL --format csv|xlsx|html --output FILE
perf-benchmark export   --db RESULT.db --run-id RUN_ID --format html --output FILE
perf-benchmark export   --db RESULT.db --run-ids RUN_A,RUN_B --format csv|html --output FILE
perf-benchmark stats    --config CASE.toml [--output stats.html] [--max-samples N]
perf-benchmark stats    --dataset-path DATA --dataset-adapter openqa --output stats.html
perf-benchmark normalize --config CASE.toml --output normalized.jsonl
perf-benchmark convert-longbench --input-dir DATA --templates TEMPLATES.json --output OUT.jsonl
perf-benchmark convert-zhuge-loogle --input-dir DATA --output OUT.jsonl [--deduplicate]
perf-benchmark sync-remote --db-file RESULT.db
perf-benchmark run-plan --file experiments.json [--dry-run]
perf-benchmark schema [--output schema.json]
```

所有运行命令都支持全局 `--debug`。`export` 还支持 `--metrics`、`--metric-stats`、`--lower-metrics`、质量阈值和按 run tag 分组。
