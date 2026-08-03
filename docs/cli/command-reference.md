# CLI 命令参考

```text
perf-benchmark run      [--config CASE.toml] [--set PATH=VALUE ...] [直接配置参数 ...]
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
perf-benchmark run-plan --file experiments.json [--dry-run]
perf-benchmark schema [--output schema.json]
```

所有运行命令都支持全局 `--debug`。`export` 还支持 `--metrics`、`--metric-stats`、`--lower-metrics`、质量阈值和按 run tag 分组。

`run` 的准备顺序是：必要的 Hub resource acquisition、prepared dataset、Selection、完整固定
Trial allocation，然后才是 target model discovery、server diagnostics 和 MySQL connectivity
preflight。Hub 下载是准备流量；后四类调用是 target/result-sink 流量。固定并发或固定活跃
Session 的初始供给不足时，命令在本地报出 eligible/reserved/required/configured target，
不会创建 running Run/Trial，也不会访问 target、diagnostics 或 MySQL。

若 `target.model` 为空且 `dataset.tokenizer.kind = "auto"`，`run` 先以 `tokenizer = None` 构建
prepared facts。input-token-range/length pair eligibility 依赖 token 长度时，只有所有 unit 已有
`input_tokens` 才继续 allocation；存在缺失值则在所有 target 调用前失败，并要求显式 model 或
exact local tokenizer。allocation 成功后才 discovery model 和解析 tokenizer；effective config
记录解析后的 tokenizer identity，请求 payload 使用解析后的 tokenizer，而 prepared manifest/
ComponentGraph 的 dataset binding 保留 prepare 时实际未使用 tokenizer 的事实。

server diagnostics probe 只有成功后才参与 Trial capture。`on_unavailable = "warn"` 的 probe
失败会输出明确原因、禁用该插件的 measured-phase 前后采集并继续 benchmark；`error` 会终止运行。

`run` 和 `validate` 不强制使用 TOML。每个配置路径会自动生成 `--section-field` 参数，例如：

```text
target.base_url       → --target-base-url
dataset.path          → --dataset-path
workload.concurrency  → --workload-concurrency
metadata.cpu          → --metadata-cpu
```

高频字段另有 `--base-url`、`--model`、`--concurrency`、`--cpu` 等短别名。参数由当前 Pydantic Schema 自动生成，不维护独立的手写字段清单。

`profile-generation` 先按配置构建一次 run-scoped prepared dataset，再以只读方式流式提取 input/output token、会话轮数、system prompt、下一轮新增 token 和联合会话 shape。临时 prepared DB 会在命令结束时释放，输出的 profile JSON 可被 `synthetic-token` manifest 引用。若配置未提供 tokenizer，可用 `--tokenizer-path` 指定本地目录；不提供 tokenizer 时仍会使用数据中已记录的 token 数，但无法精确拆分 system/user 文本 token。
