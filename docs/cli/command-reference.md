# CLI 命令参考

```text
perf-benchmark run      [--config CASE.toml] [--resume-run-id RUN_ID] [--set PATH=VALUE ...] [直接配置参数 ...]
perf-benchmark validate [--config CASE.toml] [--set PATH=VALUE ...] [直接配置参数 ...]
perf-benchmark export   --db RESULT.db --trial-id TRIAL --format csv|xlsx|html --output FILE
perf-benchmark export   --db RESULT.db --run-id RUN_ID --format html --output FILE
perf-benchmark export   --db RESULT.db --run-ids RUN_A,RUN_B --format csv|html --output FILE
perf-benchmark stats    --config CASE.toml [--output stats.html] [--max-samples N]
perf-benchmark stats    --dataset-path DATA --dataset-adapter openqa --output stats.html
perf-benchmark normalize --config CASE.toml --output normalized.jsonl
perf-benchmark profile-generation --config CASE.toml --output profile.json
                                  [--tokenizer-path DIR] [--trust-remote-code]
                                  [--max-samples N] [--max-shapes N]
perf-benchmark convert-longbench --input-dir DATA --templates TEMPLATES.json --output OUT.jsonl
perf-benchmark convert-zhuge-loogle --input-dir DATA --output OUT.jsonl [--deduplicate]
perf-benchmark sync-remote --db-file RESULT.db
perf-benchmark reproject --db RESULT.db --run-id RUN_ID [--dry-run]
perf-benchmark run-plan --file experiments.json [--dry-run]
perf-benchmark schema [--output schema.json]
```

所有运行命令都支持全局 `--debug`。`export` 还支持 `--metrics`、`--metric-stats`、`--lower-metrics`、质量阈值和按 run tag 分组。

`run --resume-run-id` 用于继续 manifest 一致的中断 Run。它跳过 completed Trial/repetition，
拒绝 effective config、prepared/selection identity、component graph 或 Trial Plugin 不一致的恢复，
也拒绝覆盖同名 incomplete Trial。resume 不会重新解释或删除已持久化事实。

`run` 和 `validate` 不强制使用 TOML。每个配置路径会自动生成 `--section-field` 参数，例如：

```text
target.base_url       → --target-base-url
dataset.path          → --dataset-path
workload.concurrency  → --workload-concurrency
metadata.cpu          → --metadata-cpu
```

高频字段另有 `--base-url`、`--model`、`--concurrency`、`--cpu` 等短别名。参数由当前 Pydantic Schema 自动生成，不维护独立的手写字段清单。

`profile-generation` 先按配置构建一次 run-scoped prepared dataset，再以只读方式流式提取 input/output token、会话轮数、system prompt、下一轮新增 token 和联合会话 shape。临时 prepared DB 会在命令结束时释放，输出的 profile JSON 可被 `synthetic-token` manifest 引用。若配置未提供 tokenizer，可用 `--tokenizer-path` 指定本地目录；不提供 tokenizer 时仍会使用数据中已记录的 token 数，但无法精确拆分 system/user 文本 token。

`reproject` 只接受 canonical schema v5 中已完成且保存了有效 measured start/end 的 Trial。它使用当前
公式版本和 Trial 开始时冻结的 projection policy 重新生成 metric points，旧公式版本继续保留；
`--dry-run` 只显示版本变化和目标 Trial。

OpenAI Responses API 使用 canonical `openai-responses` Protocol Plugin：

```toml
[target.protocol]
kind = "openai-responses"
endpoint = "/v1/responses"
stream = true
```

该插件支持 stream/non-stream、usage/cached-token、文本与 reasoning delta、function-call 参数，
并把 failed/incomplete 响应显式映射为协议错误。
