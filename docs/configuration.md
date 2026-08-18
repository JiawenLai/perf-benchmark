# 配置

Benchmark Case 使用 YAML。根节点只有以下八个部分：

```yaml
seed: 2024
metadata: {}
target: {}
dataset: {}
selection: {}
trials: {}
warmup: null
quality: {}
results: {}
```

其中 `target`、`dataset`、`trials`、`results` 必须提供满足所选模式的字段。模型使用 Pydantic strict validation，未知字段、错误类型和冲突组合会在发请求前失败。

## 配置优先级

从低到高：

1. 模型默认值。
2. YAML 文件。
3. `--set PATH=VALUE`。
4. `--base-url`、`--protocol`、`--concurrencies` 等直接参数。

`--set` 的值按 YAML 标量或集合解析：

```bash
uv run perf-benchmark run --config case.yaml \
  --set trials.concurrencies='[8, 16]' \
  --set target.protocol.stream=false
```

## 核心部分

| 部分 | 说明 |
| --- | --- |
| `seed` | 全局随机种子，默认 `2024` |
| `metadata` | CPU、GPU、引擎、软件和硬件描述 |
| `target` | 服务地址、模型、协议、中间件、额外请求字段、服务端诊断 |
| `dataset` | 数据源或生成器、Profile、tokenizer、work dir、内存边界、缓存策略 |
| `selection` | 输入 token 范围和 user quota |
| `trials` | Trial kind、负载点、候选数、duration、repetition、Session 策略、SLO；`session-request-rate` 可用 `ready_selection` |
| `warmup` | disabled、request-count、request-ratio、first-turn |
| `quality` | goodput、capacity、sweep guard、steady、client health |
| `results` | SQLite、队列/batch、reporter、exporter、MySQL sink |

## 最小独立请求示例

```yaml
target:
  base_url: http://127.0.0.1:8000
  model: model-name
  protocol:
    kind: openai-chat

dataset:
  path: requests.jsonl
  profile: openai-messages
  work_dir: work/case

trials:
  kind: open-loop
  concurrencies: [64]
  request_rate: 20
  arrival: poisson
  measured_candidates_count: 1000
  max_duration: 5m

results:
  database: results/case.db
```

## 最小 Session 示例

```yaml
target:
  base_url: http://127.0.0.1:8000
  model: model-name

dataset:
  path: conversations.jsonl
  profile: openai-conversation
  work_dir: work/session

trials:
  kind: fixed-active-sessions
  active_sessions: 20
  max_in_flight_requests: 20
  measured_candidates_count: 100
  think_time:
    kind: fixed
    seconds: 1
  context:
    kind: recorded

results:
  database: results/session.db
```

## 路径和秘密

- `dataset.path`、`dataset.work_dir`、`dataset.tokenizer.path`、`results.database` 和 exporter output 相对配置文件目录解析。
- API key 使用 `PERF_TARGET_API_KEY`。
- MySQL 使用 `PERF_MYSQL_HOST`、`PERF_MYSQL_PORT`、`PERF_MYSQL_USER`、`PERF_MYSQL_PASSWORD`、`PERF_MYSQL_DB`。
- 凭据字段写入 YAML 会被拒绝。

## 当前字段目录

不要维护第二份容易过期的完整字段表，直接查询代码生成的目录：

```bash
uv run perf-benchmark run --help-config
uv run perf-benchmark run --help-config dataset
uv run perf-benchmark run --help-config trials
uv run perf-benchmark run --help-config quality
```
