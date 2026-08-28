# 配置

每个 YAML 是一份 **Benchmark Definition**：底盘拥有的 `benchmark`，加上显式插件实例 `activations`。互斥组合示例见 [examples/](examples/README.md)。

```yaml
benchmark:
  seed: 2024
  quality: {}
  fact_store:
    database: results/benchmark.db
activations: []
```

`benchmark` 不是插件：它给出全局 seed、质量规则和 SQLite Fact Store。数据、Selection、负载、协议、导出都必须是 Activation。

## 必需的运行插件

恰好一个 `dataset`、`selection`、`workload`、`protocol` Contract。`name` 只在文件内标识实例；底盘按 Plugin 提供的 Contract 解析，不依赖保留名。

```yaml
benchmark:
  fact_store:
    database: results/case.db
activations:
  - name: production-corpus
    plugin: openai-messages-dataset
    config:
      path: requests.jsonl
      work_dir: work/case
  - name: deterministic-selection
    plugin: selection
  - name: steady-load
    plugin: fixed-concurrency
    config:
      concurrency: 16
      measured_candidates_count: 1000
      max_duration: 5m
  - name: primary-api
    plugin: openai-chat
    config:
      base_url: http://127.0.0.1:8000
      model: model-name
      endpoint: /v1/chat/completions
      stream: true
```

一个插件实例只配置一个完整能力。`fixed-concurrency` 内部拥有到达、准入、重试和 Session 语义；`openai-chat` 内部拥有鉴权头、超时、流解析和时序提取。

Session workload 的 `config` 仍可声明 `think_time`、`context`、`ready_selection`、`session_admission` 和错误策略；这些是 workload 内部选项，不是额外 Activation。

## 可选执行插件

Exporter、Reporter、Result Sink、telemetry、analyzer 可按声明顺序激活多个：

```yaml
  - name: html-report
    plugin: html-exporter
    config:
      output: results/report.html
  - name: terminal-report
    plugin: console-reporter
    config: {}
  - name: mysql
    plugin: mysql-result-sink
    config:
      connect_timeout_s: 5
```

`name` 必须唯一。插件不能互相 import；只有 Host Contract 可跨边界。MySQL 连接只从 `PERF_MYSQL_HOST` / `PERF_MYSQL_PORT` / `PERF_MYSQL_USER` / `PERF_MYSQL_PASSWORD` / `PERF_MYSQL_DB` 读取。

## 质量判据

| 字段 | 作用 |
| --- | --- |
| `benchmark.quality.goodput` | 单请求样本门槛，只影响 goodput 计数 |
| workload `slo` | 自适应并发搜索的通过/失败条件 |
| workload `stop` | 可选提前结束 Sweep；省略 = 不生效 |

`steady` / `client_health` 是资格事实（例如 exit 3 的 `sweep_qualified`），不是额外指标门槛。闭环 load 才切稳态窗：`fixed-concurrency` 用在飞请求 vs `concurrency`；`fixed-active-sessions` 用活跃 Session vs `active_sessions`。开环 workload 投影为 `signal_not_applicable`。`client_health.name: resource_ceilings` 只接受可选 `max_cpu_utilization` / `max_rss_utilization`。

`quality.observation_exposition` 省略 = 关闭。配置后进程内暴露 `GET /metrics`：

```yaml
benchmark:
  quality:
    observation_exposition:
      host: 127.0.0.1
      port: 9108
    goodput:
      - metric: ttft
        operator: "<="
        threshold: 2s
```

```bash
perf-benchmark observe --url http://127.0.0.1:9108/metrics
```

SLO / stop 用 `指标_统计`（`ttft_p90`、`workload_rps`）；时间用 duration（`1ms` / `1s` / `1m`）。goodput **不要**写统计后缀。`mean`/`avg` 归一为目录里的 `am`。

## 覆盖、路径和秘密

Direct CLI 与 YAML 同构，`run` 和 `tui` 共用；值是 YAML 字面量。优先级 Direct CLI > `--set` > YAML。改 Plugin Identity 用 `--dataset-plugin` 等，不要 `--set activations.N.plugin`。

```bash
uv run perf-benchmark run --config case.yaml --workload.concurrency=32
uv run perf-benchmark run --config case.yaml --set activations.2.config.concurrency=32
```

相对路径以 YAML 目录为基准。单 key：`PERF_TARGET_API_KEY`；多 key：逗号分隔的 `PERF_TARGET_API_KEYS`（互斥）。Protocol 只配 `api_key_strategy` 与可选 `api_key_weights`。YAML 中的 `api_key` 和 MySQL 凭据会被拒绝。

## 请求级取消与重试

省略 `cancel` = 不取消；`cancel: {}` 校验失败。没有概率字段或 `enabled` 开关。

```yaml
  - name: cancellable-load
    plugin: fixed-concurrency
    config:
      concurrency: 16
      measured_candidates_count: 1000
      cancel:
        chunk:
          distribution: constant
          value: 4
        time:
          distribution: lognormal
          mean: 2s
          stddev: 500ms
          min: 500ms
          max: 10s
      retry:
        max_retries: 1
        reasons: [policy_cancelled]
        backoff:
          distribution: constant
          value: 100ms
```

`cancel.chunk` 只适用于标准 Output Chunk 的流式协议；非流式只用 `cancel.time`。两者可同时配，先到的触发。计时从 Attempt 进入 Transport 开始。`retry` 是 Logical Request 级；取消 Attempt 仅在 `reasons` 含 `policy_cancelled` 时重试。有界 Distribution：`constant`、`uniform`、`normal`、`lognormal`、`exponential`、`poisson`、`zipf`、`weighted`、`mixture`。duration 必须带单位（`ns`/`us`/`ms`/`s`/`m`）。

```bash
uv run perf-benchmark run --help-config benchmark
uv run perf-benchmark run --help-config activations
```
