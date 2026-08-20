# 配置

每个 YAML 文件是一份 **Benchmark Definition**。它只包含底盘拥有的
`benchmark` 与显式插件实例 `activations`：

```yaml
benchmark:
  seed: 2024
  selection: {}
  quality: {}
  fact_store:
    database: results/benchmark.db

activations: []
```

`benchmark` 不是插件配置。它定义一次实验共同使用的随机种子、选择规则、质量规则和
SQLite Fact Store。数据输入、负载模型、目标协议、导出和结果交付都必须是一个
Activation 的 `config`。

## 必需的运行插件

每份 Definition 必须恰好提供一个 `dataset`、一个 `workload` 和一个 `protocol`
Contract。名称只在该文件中标识实例，可以任意取；底盘按 Plugin 提供的 Contract
解析实例，不依赖 `dataset`、`target` 等保留名称。

```yaml
benchmark:
  fact_store:
    database: results/case.db

activations:
  - name: production-corpus
    plugin: builtin/jsonl-dataset
    config:
      path: requests.jsonl
      profile: openai-messages
      work_dir: work/case

  - name: steady-load
    plugin: builtin/fixed-concurrency
    config:
      concurrency: 16
      measured_candidates_count: 1000
      max_duration: 5m

  - name: primary-api
    plugin: builtin/openai-chat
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
    plugin: builtin/html-exporter
    config:
      output: results/report.html

  - name: terminal-report
    plugin: builtin/console-reporter
    config: {}
```

同一个已安装插件可以有多个 Activation，但每个 `name` 必须唯一。exclusive Contract
要求一个 provider；multi-provider Contract 使用 YAML 中的 Activation 顺序。插件之间
不能相互导入或声明依赖，只有 Chassis 定义并版本化的 Host Contract 可以跨边界通信。

## 覆盖、路径和秘密

YAML 是唯一的插件选择入口。`--set` 只覆盖已存在的值，不创建或自动选择插件：

```bash
uv run perf-benchmark run --config case.yaml \
  --set activations.1.config.concurrency=32 \
  --set activations.2.config.stream=false
```

相对路径以 YAML 文件目录为基准；包括 `benchmark.fact_store.database` 与插件配置中的
`path`、`work_dir`、`output`。API key 只从运行环境读取：单值使用
`PERF_TARGET_API_KEY`，多值使用逗号分隔的 `PERF_TARGET_API_KEYS`（两者互斥，列表项会
trim）。Protocol Activation 默认按 `round-robin` 为每个逻辑请求选择 Key；也可以配置
`api_key_strategy: random`，并通过与 Key 顺序一一对应的 `api_key_weights` 设置权重。权重
必须是正的有限整数或浮点数；省略时各 Key 权重均为 `1.0`。例如：

```yaml
activations:
  - name: primary-api
    plugin: builtin/openai-chat
    config:
      base_url: http://127.0.0.1:8000
      api_key_strategy: random
      api_key_weights: [1, 3, 1]
```

随机选择由 Run 的全局 Seed 和稳定逻辑请求身份派生，不受并发完成顺序影响；同一逻辑
请求的重试沿用原 Key。`api_key_weights` 的数量必须和 Key 数量一致，且不能用于
`round-robin`。Key 列表中的空项、重复项或控制字符会在 Run 启动时拒绝；两种环境变量
都未设置时为无托管认证模式。`extra_headers` 可配置任意自定义头；无托管 Key 时其中
的 `Authorization` 原样发送，有托管 Key 时由选择器生成的 `Authorization: Bearer ...`
覆盖同名头。每个 Run 会冻结这份配置。

诊断只记录实际送入传输层的 attempt 所使用的 API Key Slot 序号和次数（成功、失败和重试
都会计数；未发送、取消或过期的请求不计数）。Key 值、Header 值和可逆指纹不会写入日志、
provenance、结果库或报告；无托管 Key 时不会产生 Slot 统计。MySQL Result
Sink 的连接信息只从 `PERF_MYSQL_*` 环境变量读取。YAML 中的 `api_key` 和 MySQL 凭据会
被拒绝。

插件在进程启动时通过 Python entry point 发现；增加或修改插件代码后重启服务。没有热
安装、热卸载或隐式回退。

## 请求级取消与重试

取消配置写在 workload Activation 的 `config` 中。省略 `cancel` 表示不取消；`cancel: {}`
会直接校验失败。取消没有概率字段，也没有 `mode` 或 `enabled` 开关。

```yaml
  - name: cancellable-load
    plugin: builtin/fixed-concurrency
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
