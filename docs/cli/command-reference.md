# CLI 命令参考

```text
perf-benchmark run      [--config CASE.toml] [--set PATH=VALUE ...] [直接配置参数 ...]
perf-benchmark export   --db RESULT.db --trial-id TRIAL --format csv|xlsx|html --output FILE
perf-benchmark export   --db RESULT.db --run-id RUN_ID [--include-interrupted] --format html --output FILE
perf-benchmark export   --db RESULT.db --run-ids RUN_A,RUN_B --format csv|html --output FILE
perf-benchmark stats    --config CASE.toml [--output stats.html] [--max-samples N]
perf-benchmark stats    --dataset-path DATA --dataset-adapter openqa --output stats.html
perf-benchmark profile-generation --config CASE.toml --output profile.json
                                  [--tokenizer-path DIR] [--trust-remote-code]
                                  [--max-samples N] [--max-shapes N]
perf-benchmark sync-remote --db-file RESULT.db
perf-benchmark run-plan --file experiments.json [--dry-run]
```

所有运行命令都支持全局 `--debug`。`export` 还支持 `--metrics`、`--metric-stats`、`--lower-metrics`、质量阈值和按 run tag 分组。

设置环境变量 `PERF_LOG_DIR` 会自动将日志保存为该目录下的 `perf-benchmark.log`；也可以使用全局
`--log-file PATH` 覆盖日志文件路径，并通过 `--log-max-bytes` 与 `--log-backup-count` 配置轮转。

Run 是不可分割的连续实验。进程退出、人工取消或持久化异常会将 Run 标记为 `interrupted`；
已持久化事实仍保留用于审计，但不能作为正式性能结论，也不能继续执行。重新压测必须创建新的 Run。

`export` 默认只接受 `completed` Run。`--include-interrupted` 仅允许单个中断 Run 的审计导出，
报告会明确标记 `AUDIT ONLY`，不能与其他 Run 做正式对比。

`run` 不强制使用 TOML。每个配置路径会自动生成 `--section-field` 参数，例如：

```text
target.base_url       → --target-base-url
dataset.path          → --dataset-path
workload.concurrency  → --workload-concurrency
metadata.cpu          → --metadata-cpu
```

高频字段另有 `--base-url`、`--model`、`--concurrency`、`--cpu` 等短别名。参数由当前 Pydantic Schema 自动生成，不维护独立的手写字段清单。

`profile-generation` 先按配置构建一次 run-scoped prepared dataset，再以只读方式流式提取 input/output token、会话轮数、system prompt、下一轮新增 token 和联合会话 shape。临时 prepared DB 会在命令结束时释放，输出的 profile JSON 可被 `synthetic-token` manifest 引用。若配置未提供 tokenizer，可用 `--tokenizer-path` 指定本地目录；不提供 tokenizer 时仍会使用数据中已记录的 token 数，但无法精确拆分 system/user 文本 token。

OpenAI Responses API 使用 canonical `openai-responses` Protocol Plugin：

```toml
[target.protocol]
kind = "openai-responses"
endpoint = "/v1/responses"
stream = true
```

该插件支持 stream/non-stream、usage/cached-token、文本与 reasoning delta、function-call 参数，
并把 failed/incomplete 响应显式映射为协议错误。
