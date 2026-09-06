# 本地四信号观测平台

Alloy 负责采集和转发，Prometheus / Tempo / Loki / Pyroscope 分别保存指标、Trace、日志和 Profile，Grafana 统一查看。SQLite 仍是每次 Benchmark 的唯一权威结果。本目录是本机诊断部署，四个后端使用本地持久卷，没有云账号依赖。

## 启动

在仓库根目录执行：

```bash
uv sync --extra observation
docker compose -f examples/observation/compose.yaml up -d
```

| 入口 | 地址 |
| --- | --- |
| Grafana | http://127.0.0.1:3000 |
| Alloy 组件与目标状态 | http://127.0.0.1:12345 |
| OTLP HTTP / gRPC | 127.0.0.1:4318 / 4317 |
| Profile SDK 接收端 | http://127.0.0.1:9999 |
| Prometheus | http://127.0.0.1:9090 |
| Tempo / Loki / Pyroscope | 127.0.0.1:3200 / 3100 / 4040 |

Grafana 首次登录 admin/admin，登录后设置密码。所有映射端口限制为 loopback；远程服务的 metrics 是 Alloy 主动访问，不要求把本地平台开放到外网。容器里的 localhost 指容器自身，访问宿主机请使用 host.docker.internal。

Grafana 的 Performance 文件夹提供三个看板：

- **perf-benchmark Observation**：客户端派生指标、正式结果点、Python/worker/Observer 资源和客户端 Trace。
- **Inference engines — native metrics**：vLLM/SGLang 原生 metrics 与可选 DCGM。没有目标或服务未暴露某指标时显示 No data，不填零。
- **Observation platform — four signals**：平台 scrape 健康、日志和 Alloy 自身的 CPU Profile。

Alloy 替换了原 Collector，Prometheus 不再重复 scrape；Alloy 使用 remote_write 发送样本及 exemplar。Prometheus、Tempo、Loki 的诊断保留期为 24 小时；Run/Trial labels 属于这个有限诊断窗口，长期压测明细在 SQLite。Pyroscope 默认磁盘策略见对应版本配置，长时间部署应显式配置容量/保留策略并监控磁盘。

Docker 日志发现只选择 Compose project=perf-benchmark-observation 的容器。Docker socket 挂载用于发现和读日志；`:ro` 是挂载属性，不等于 Docker API 的只读授权。此配置用于可信本机，远端部署使用受限日志采集权限。不会采集其他已有容器的日志。

## 接入 Benchmark

在 Run 配置顶层设置 observation，不能放进 Stage settings：

```yaml
observation:
  enabled: true
  host: 0.0.0.0
  port: 9464
  poll_seconds: 2
  page_size: 500
  sample_rate: 0.01
  slow_seconds: 10
  slow_spans_per_second: 20
  otlp_endpoint: http://127.0.0.1:4318/v1/traces
```

host=0.0.0.0 让 Docker Desktop 中的 Alloy 能访问宿主机 Observer，应限制主机防火墙访问。它是 metrics 监听地址，不改变被测服务的地址。

本仓库已有本地 Ollama、OpenQA 与 tokenizer 的情况下，可直接跑两个请求验证闭环：

```bash
uv run --extra observation perf-benchmark run examples/observation/ollama.yaml \
  2> examples/observation/logs/benchmark.log
```

结果写入 examples/observation/results/ollama.db；该小规模功能配置使用 100% 客户端采样，正式压测恢复 1%。
它没有启用 Ollama 服务端 Span 或 profiler；首次使用时按本机位置检查配置中的 dataset/tokenizer 路径。

补导已有数据库：

```bash
uv run --extra observation perf-benchmark observe examples/debug/results/openqa.db \
  --config examples/observation/observe.yaml
```

`observer_replay=1` 表示独立 observe；重建期间 ready=0。重放时 completed counter 再增长不是新的请求吞吐，在线模式该 counter 也只反映提交结果的到达时间。正式吞吐、最终百分位由 Metrics/ResultReader 提供。

资源标签：benchmark 是 Python host，workers 是它的子进程（包括正式 Go executor，排除 Observer），benchmark_total 是两者当次采样的合计；observer 单独展示。CPU 的 100% 为一核，新进程第一次采样没有 CPU 区间。RSS 合计可能重复计算共享页，不是物理独占内存。

`slow_spans_per_second` 限制未 head-sample 的慢请求概要，默认每秒 20 Span、最多一秒预算的突发（低于 1/s 时允许一个 Span）。Head-selected、错误和重试概要不受该慢请求预算限制，但仍受队列总容量限制。预算跳过计入 trace_sampled_out，网络/拥塞损失计入 trace_dropped；前者不等于 Observer 故障。慢概要是尽力导出，预算也可能使一条 Trace 的概要不完整；全部正式请求结果仍在 SQLite。

## 预留 vLLM / SGLang /metrics

当前没有这两类真实服务，`targets/engines.json` 默认为 `[]`。部署后把对应 ip:port 加入该文件；文件发现每 5 秒刷新，不需要重建镜像或重启 Benchmark。示例：

```json
[
  {
    "targets": ["192.0.2.10:8000"],
    "labels": {
      "engine": "vllm",
      "service_name": "vllm",
      "__scheme__": "http",
      "__metrics_path__": "/metrics"
    }
  },
  {
    "targets": ["192.0.2.11:30000"],
    "labels": {
      "engine": "sglang",
      "service_name": "sglang",
      "__scheme__": "http",
      "__metrics_path__": "/metrics"
    }
  }
]
```

192.0.2.x 是文档示例地址，使用前替换为真实服务。最终请求为 http://ip:port/metrics。SGLang 通常需要启动时加 `--enable-metrics`；vLLM 的 OpenAI-compatible 服务提供 `/metrics`。本轮只接这个接口，不启用两者的 Trace 或 detailed tracing。[SGLang](https://docs.sglang.io/docs/references/production_metrics)、[vLLM](https://docs.vllm.ai/en/latest/design/metrics/)

原始 `vllm:*` / `sglang:*` 名字和服务端 labels 保留；不同引擎的 TTFT/KV 指标不合并成同一公式，不与客户端最终指标混算。看板基于上述官方指标名，部署版本若未提供某项则保持缺失，不使用旧名 fallback。

先在 Alloy 的 prometheus.scrape.engines 组件确认目标，再查询 `up{job="inference"}`。配置目标但连接失败时为 0；未配置时没有序列。需要 TLS/鉴权时使用该 scrape 组件的标准 `tls_config` / `authorization` / `basic_auth`，凭据放本机 secret 文件，不进目标 labels 或 Run SQLite。

## GPU、日志与 Profile

GPU：将 DCGM Exporter 的 host:port 加入 `targets/gpu.json`，格式与 engine targets 相同，例 labels 为 `service_name=dcgm`。不在 macOS 上启动虚假的 GPU exporter。[DCGM](https://docs.nvidia.com/datacenter/dcgm/latest/gpu-telemetry/dcgm-exporter.html)

日志：平台容器日志自动采集；需要本机 Benchmark 日志时，把现有异步 stderr 输出重定向到本目录 logs 下：

```bash
uv run --extra observation perf-benchmark run examples/openqa-ollama.yaml \
  2> examples/observation/logs/benchmark.log
```

这些是诊断日志，不是第二套 Run 结果。也可将结构化 OTLP 日志发送到 Alloy 的 `/v1/logs`。`trace_id` 应为字段或 structured metadata，不用作 Loki 索引标签；日志未记录 Trace ID 时只做 service/time 关联，不虚构请求关联。

Profile：Alloy 默认采集自身 pprof，验证实际 `Alloy → Pyroscope → Grafana` 链路。已有 pprof 应用可加入 `targets/profiles.json`，必须提供 `service_name` label；SDK 可推送到 Alloy 9999。vLLM/SGLang 的 `/metrics` 不是 pprof 接口，不能填到 profile targets 中。[Alloy pprof](https://grafana.com/docs/alloy/latest/reference/components/pyroscope/pyroscope.scrape/)、[SDK 接收端](https://grafana.com/docs/alloy/latest/reference/components/pyroscope/pyroscope.receive_http/)

本轮没有给 Benchmark 或推理引擎增加 CPU profiler，也不宣称已经获得它们的请求级火焰图。GPU kernel 分析使用独立诊断运行中的 Nsight/PyTorch Profiler。

## 验证与关闭

```bash
docker compose -f examples/observation/compose.yaml config --quiet
docker compose -f examples/observation/compose.yaml run --rm --no-deps alloy \
  validate /etc/alloy/config.alloy
PERF_BENCHMARK_OBSERVATION_STACK=1 uv run --extra observation pytest -q tests/observation
```

集成测试会临时暴露 metrics fixture 验证 vLLM/SGLang 目标发现与原始指标保留；这不能替代真实引擎验证。性能对照不与测试、镜像构建或下载并行执行。[本轮验证记录](../../docs/observation-alloy-2026-09-05.md)包含全部五轮性能证据：功能验证通过，但 C1000 短输出的 TTFT 性能门槛未通过。

```bash
docker compose -f examples/observation/compose.yaml stop
```

停止不会删除后端持久卷。结束后如仍要查看派生指标，启动独立 observe；SQLite 正式结果始终可单独读取。

性能验证、旧 Python 参考服务的 GC 污染归因及隔离后结果见 [TTFT 验证报告](../../docs/observation-ttft-2026-09-06.md)。配对中位数验收通过不代表每轮无抖动，也不覆盖六个后端同机部署的全部竞争。
