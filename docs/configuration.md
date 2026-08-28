# 配置

每个 YAML 文件是一份 **Benchmark Definition**。它只包含底盘拥有的
`benchmark` 与显式插件实例 `activations`。按 workload / protocol / 数据源互斥组合拆分的
全量示例见 [examples/](examples/README.md)。

```yaml
benchmark:
  seed: 2024
  quality: {}
  fact_store:
    database: results/benchmark.db

activations: []
```

`benchmark` 不是插件配置。它定义一次实验共同使用的随机种子、质量规则和
SQLite Fact Store。数据输入、Selection、负载模型、目标协议、导出和结果交付都必须是一个
Activation 的 `config`。

## 必需的运行插件

每份 Definition 必须恰好提供一个 `dataset`、一个 `selection`、一个 `workload` 和一个 `protocol`
Contract。名称只在该文件中标识实例，可以任意取；底盘按 Plugin 提供的 Contract
解析实例，不依赖 `dataset`、`target` 等保留名称。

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

一个插件实例只配置一个完整能力。例如 `fixed-concurrency` 内部拥有到达、准入、重试
和 Session 调度语义；`openai-chat` 内部拥有鉴权请求头、超时、流解析、错误分类和
时序提取。它们不是单独激活的插件。

Session workload 的 `config` 仍可声明 `think_time`、`context`、`ready_selection`、
`session_admission` 和错误策略；这些是 workload 插件内部的调度选项，不是额外的
Activation。

## 可选执行插件

Exporter、Reporter 和 Result Sink 是独立的 execution 插件，可按声明顺序激活多个：

```yaml
  - name: html-report
    plugin: html-exporter
    config:
      output: results/report.html

  - name: terminal-report
    plugin: console-reporter
    config: {}
```

同一个已安装插件可以有多个 Activation，但每个 `name` 必须唯一。exclusive Contract
要求一个 provider；multi-provider Contract 使用 YAML 中的 Activation 顺序。插件之间
不能相互导入或声明依赖，只有 Chassis 定义并版本化的 Host Contract 可以跨边界通信。

## 质量判据（quality）

质量门槛只保留三件套：

| 字段 | 作用 |
|---|---|
| `benchmark.quality.goodput` | **单请求**样本门槛，只影响 goodput 计数 |
| workload `slo` | 自适应并发搜索的通过/失败条件 |
| workload `stop` | 可选提前结束 Sweep；**省略 / 为空 = 不生效** |

`steady` / `client_health` 仍是可观测性与资格事实（例如 CLI exit 3 的 `sweep_qualified`），不是额外的指标门槛。
`steady.name: fixed_target_occupancy` 表示：按固定目标占用率切稳态窗口；占用至少达到目标的 `min_ratio`，并持续 `min_duration_s`。
占用信号仅由**闭环** load 自动决定：
- `fixed-concurrency` → 在飞请求 vs `concurrency`
- `fixed-active-sessions` → 活跃 Session vs `active_sessions`
开环（`request-rate` / `historical-replay` / `session-request-rate` 等）**不切稳态窗**，投影为 `signal_not_applicable`。
`client_health.name: resource_ceilings` **只**接受可选的 `max_cpu_utilization` / `max_rss_utilization`（省略 = 不检查）。
event-loop / dispatch lag、结果队列、FD、连接池、feed starvation 是 Chassis Online Observation / Trial diagnostics，
用来感知「是不是压测工具自己成为瓶颈」，**不是**用户可配的质量门槛。

### Observation Exposition（可选）

`quality.observation_exposition` **省略 = 关闭**（默认）。配置后 Chassis 在 Load Engine 进程内暴露 Prometheus/OpenMetrics `GET /metrics`，供本机 `observe` / Prometheus / Grafana scrape。这是诊断平面，**不是**正式结果投影权威。

```yaml
benchmark:
  quality:
    observation_exposition:
      host: 127.0.0.1   # 默认；改 0.0.0.0 前请明确接受局域网暴露
      port: 9108        # 默认；0 = 系统分配临时端口（仅测试）
```

启用后另开终端：

```bash
perf-benchmark observe --url http://127.0.0.1:9108/metrics
```

`observe` 只 scrape `/metrics`；exposition 未开或不可达会明确失败。Catalog `prometheus-telemetry` 仍是可选额外 sink，不拥有该 scrape 面。

统一写法：SLO / stop 用 `指标_统计`（如 `ttft_p90`、`ttft_mean`、`workload_rps`），
时间阈值用 duration 字符串（`1ms` / `1s` / `1m` / `1h`）。`mean`/`avg` 归一成目录里的 `am`。
goodput 是单请求样本，**不要**写统计后缀：

```yaml
benchmark:
  quality:
    goodput:
      - metric: ttft
        operator: "<="
        threshold: 2s
```

workload 侧：

```yaml
  - name: load
    plugin: fixed-concurrency
    config:
      concurrency: [1, 2, 4, 8]
      slo:
        criteria:
          - metric: ttft_p95
            operator: "<="
            threshold: 2s
      # stop 省略 = 不提前停 Sweep
```

仍支持拆开的 `metric` + `statistic` 旧写法。

## 覆盖、路径和秘密

合同路径 Direct CLI 与 YAML 同构，`run` 和 `tui` 共用；值是 YAML 字面量，优先级 Direct CLI > `--set` > YAML。`--set activations.N.plugin` 仍禁止；改 Plugin Identity 用 `--dataset-plugin` 等，或 YAML / TUI 向导。

```bash
uv run perf-benchmark run --config case.yaml --workload.concurrency=32
uv run perf-benchmark run --config case.yaml --set activations.2.config.concurrency=32
```

相对路径以 YAML 文件目录为基准；包括 `benchmark.fact_store.database` 与插件配置中的
`path`、`work_dir`、`output`。API key 只从运行时环境读取：单 key 使用
`PERF_TARGET_API_KEY`，多 key 使用逗号分隔的 `PERF_TARGET_API_KEYS`，两者互斥；空值、重复
值和控制字符会在准备前拒绝。Protocol Activation 只配置 `api_key_strategy: round-robin`
或 `random` 及可选的 `api_key_weights`，不会保存 key 值。MySQL Result Sink 的连接信息只从
`PERF_MYSQL_*` 环境变量读取。YAML 中的 `api_key` 和 MySQL 凭据会被拒绝。

插件在进程启动时通过 Python entry point 发现；增加或修改插件代码后重启服务。没有热
安装、热卸载或隐式回退。

## 请求级取消与重试

取消配置写在 workload Activation 的 `config` 中。省略 `cancel` 表示不取消；`cancel: {}`
会直接校验失败。取消没有概率字段，也没有 `mode` 或 `enabled` 开关。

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

`cancel.chunk` 只适用于声明标准 Output Chunk capability 的流式协议；非流式请求只支持
`cancel.time`。两者可以同时配置，先达到的阈值触发取消；第 N 个可见输出 chunk 会先被
记录。取消计时从 Attempt 进入 Transport Runtime、也就是发送请求开始计算。取消策略同样
作用于 warmup 和每次 retry Attempt。

所有标量都使用统一的 bounded Distribution：`constant`（固定值）、`uniform`、`normal`、
`lognormal`、`exponential`、`poisson`、`zipf`、`weighted` 和 `mixture`。duration 必须带
显式单位（`ns`、`us`、`ms`、`s`、`m`）；`min`/`max` 是硬边界，`lognormal` 的
`mean`/`stddev` 表示最终值空间。chunk 分布采样后使用 half-up 取整。

`retry` 是 Logical Request 级策略，独立请求和 Session Turn 使用相同契约。取消的 Attempt
只有在 `reasons` 包含 `policy_cancelled` 且尚未达到 `max_retries` 时才会重试；每个新 Attempt
重新采样取消阈值。取消不会被计为成功或服务错误，且完整响应性能指标排除取消 Attempt。

协议不支持 chunk 取消时，预检会直接报告类似 `protocol 'name' does not provide standard
Output Chunk events` 的错误；不会静默降级为原始 frame 或 time-only。

## 当前目录

```bash
uv run perf-benchmark run --help-config benchmark
uv run perf-benchmark run --help-config activations
```
