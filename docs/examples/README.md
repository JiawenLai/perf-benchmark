# Benchmark Definition 示例

每份 YAML 都是一份完整的 `Benchmark Definition`（`benchmark` + `activations`）。
互斥组合拆成多文件；单文件内 `dataset` / `workload` / `protocol` 各只能有一个。

质量门槛只保留三件套：`goodput`（单请求）/ workload `slo`（搜并发）/ workload `stop`（提前停 Sweep；省略=关）。
指标用 `ttft_p95` 这类复合名；goodput 只用 `ttft` / `e2e` 等单值 + duration（`2s`）。
语料用 Dataset Plugin 身份绑定形状（如 `openai-messages-dataset`）+ `path`；Hub 还可选 `split`（默认 `train`，本地 path 可省略）。临时字段映射用 `field-map-dataset`；无源合成用 `generated-dataset`。
`steady` 只配 `name` / `min_ratio` / `min_duration_s`；占用信号仅闭环 load 自动推断（`fixed-concurrency`→`concurrency`，`fixed-active-sessions`→`active_sessions`）。开环 workload **没有稳态窗**。
`client_health.name: resource_ceilings` 只配可选 CPU/RSS 上限；lag/队列/FD/连接池/feed 由遥测感知，不作门槛。

```bash
export PERF_TARGET_API_KEY='sk-xxx'
# 若启用 mysql-result-sink：
# export PERF_MYSQL_HOST=127.0.0.1 PERF_MYSQL_USER=bench PERF_MYSQL_PASSWORD=secret PERF_MYSQL_DATABASE=perf

uv run perf-benchmark run --config docs/examples/full-independent-closed-loop-chat.yaml
```

| 文件 | 覆盖重点 |
|---|---|
| [`full-independent-closed-loop-chat.yaml`](full-independent-closed-loop-chat.yaml) | 独立闭环 + 流式 Chat；goodput / slo + 可选 exporter/reporter/sink/telemetry/analyzer |
| [`full-independent-request-rate.yaml`](full-independent-request-rate.yaml) | 独立开环 `request-rate` + goodput / slo |
| [`full-independent-historical-replay.yaml`](full-independent-historical-replay.yaml) | 独立 `historical-replay` + goodput |
| [`full-session-fixed-active.yaml`](full-session-fixed-active.yaml) | Session `fixed-active-sessions` + goodput（无 slo） |
| [`full-session-request-rate.yaml`](full-session-request-rate.yaml) | Session `session-request-rate` + `session_admission` + goodput |
| [`full-tokenizer-random.yaml`](full-tokenizer-random.yaml) | `tokenizer-random` 合成语料（禁止 path/profile）+ goodput |
| [`full-embeddings-no-stream.yaml`](full-embeddings-no-stream.yaml) | 非流式 embeddings（仅 `cancel.time`；goodput 用 e2e） |

相对路径以各 YAML 文件所在目录为基准；示例中的 `data/`、`work/`、`results/` 需自行准备或改路径。
鉴权与 MySQL 凭据不得写入 YAML。

字段目录：

```bash
uv run perf-benchmark run --help-config
uv run perf-benchmark run --help-config activations
```
