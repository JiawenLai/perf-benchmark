# perf-benchmark 标准部署

面向独立 Linux 跳板机压测远端 GPU 推理服务的单节点部署。跳板机运行 perf-benchmark、每 Run 一个 Observer 和 Alloy 四信号平台；GPU 服务器运行推理服务、DCGM Exporter 及按需启用的 profiler。两者通过可路由的内网连接，不共享 localhost、文件系统或 GPU 设备。单节点后端使用持久卷，不提供高可用；正式压测结果始终是跳板机上的每 Run 一个 SQLite 文件。

```mermaid
flowchart LR
  subgraph J[跳板机]
    B[perf-benchmark 多个 Run] --> S[各自 SQLite]
    S --> O[各自 Observer / 动态端口]
    O --> F[各自 Alloy 发现文件]
    A[Alloy] --> O
    F --> A
    O -->|OTLP| A
    A --> P[Prometheus / Tempo / Loki / Pyroscope]
    G[Grafana] --> P
  end
  subgraph R[远端 GPU / 推理服务器]
    M[推理 API 与 metrics]
    D[DCGM Exporter]
    Q[可选 pprof 服务]
  end
  B -->|HTTP 请求| M
  A -->|拉取原生指标| M
  A -->|拉取 GPU 指标| D
  A -->|可选 Profile| Q
```

## 1. 跳板机准备

使用 Linux x86_64/arm64、Python 3.11+、Go 1.23+、uv、Docker Engine 与 Compose v2。macOS 可用于开发验证，Docker Desktop 需允许访问宿主机。部署前由管理员安装这些工具；不在 GPU 服务器安装压测客户端。

将本仓库的确定版本检出到跳板机，在仓库根目录执行：

```bash
uv sync --locked --extra observation
uv run perf-benchmark --version
go version
cp deploy/observation/.env.example deploy/observation/.env
# 编辑 .env，将 GRAFANA_ADMIN_PASSWORD 改为随机强密码，再启动。
docker compose -f deploy/observation/compose.yaml config --quiet
docker compose -f deploy/observation/compose.yaml up -d
```

Go worker 在每个 Trial 发压前编译；预先完成依赖下载与构建缓存填充，避免现场依赖外网：

```bash
(cd perf_benchmark && go mod download && go build -mod=readonly -trimpath -o /dev/null ./plugins/executor/openai_chat/go)
```

需要推理 API 鉴权时，使用 `executor.settings.api_key_env: PERF_TARGET_API_KEY`，在启动 Run 的进程环境设置该变量；不要把实际密钥写进 YAML 监控目标。Run YAML 不执行通用 `${VAR}` 字符串替换。

数据集和 tokenizer 放在跳板机本地磁盘。提前准备依赖、模型 tokenizer 和数据缓存；SQLite/WAL 也使用本地磁盘，不能用网络共享盘充当运行中的结果存储。

## 2. 远端服务与网络

按所用推理引擎的官方部署方式安装模型并启动 API。Run YAML 的 `executor.settings.base_url` 和 `model` 必须与实际服务一致；启用其原生 metrics（如 SGLang 的 `--enable-metrics`），但不要把模型 API 的地址当作所有监控接口的地址。

| 发起方 → 接收方 | 端口 / 用途 |
| --- | --- |
| 跳板机 → 推理服务器 | 实际 API 端口，例如 8000；可能也是 `/metrics` 端口 |
| 跳板机 Alloy 容器 → GPU 服务器 | DCGM Exporter 端口，例如 9400 |
| 跳板机 Alloy 容器 → profiler | 应用真实 pprof 端口，例如 6060，仅按需 |
| Alloy 容器 → 跳板机 Observer | 系统分配端口；只允许本机 Docker 网络访问 |
| Observer → 本机 Alloy | 127.0.0.1:4318，OTLP HTTP |
| 运维浏览器 → 本机 Grafana | SSH 隧道到 127.0.0.1:3000 |

GPU 服务器的 NVIDIA 驱动、NVIDIA Container Toolkit、DCGM 必须匹配实际硬件和版本，部署示例见 [gpu/README.md](gpu/README.md)。测试远端 API/metrics 时也要从 Alloy 容器所在网络验证路由和防火墙，不能仅验证跳板机宿主机 curl。

平台发布的端口默认只绑定跳板机 loopback。远程查看可使用：

```bash
ssh -N -L 3000:127.0.0.1:3000 user@jump-host
```

浏览器打开 http://127.0.0.1:3000。多台主机同步 NTP；跨机 Trace 时间线不能用来替代客户端单调时钟测量。当前方案只配置客户端 Trace，不自动开启推理引擎服务端 Span 或 detailed tracing。

## 3. Run YAML 与并发运行

复制 [run.yaml](run.yaml)，修改数据集、tokenizer、推理 API、模型名与监控目标。可将 [requests.example.jsonl](requests.example.jsonl) 复制为 `deploy/data/requests.jsonl` 进行两条请求的功能验证；模型 tokenizer 目录按实际服务准备到 `deploy/tokenizer`。`observation.targets` 定义本次 Run 关联的引擎、GPU 和 Profile 服务；没有的目标用 `[]`，不填虚假的 endpoint。

```yaml
observation:
  enabled: true
  host: 0.0.0.0
  port: 0
  discovery_dir: observation/targets
  advertise_host: host.docker.internal
  otlp_endpoint: http://127.0.0.1:4318/v1/traces
  targets:
    engines:
      - address: gpu-server.internal:8000
        service_name: inference
        engine: vllm
        model: model-a
    gpu:
      - address: gpu-server.internal:9400
        service_name: dcgm
    profiles: []
```

`discovery_dir` 相对 **Run YAML 所在目录**解析，必须指向 Compose 挂载的同一个目录。`advertise_host` 是 **Alloy 看见的跳板机地址**；`host` 是 Observer 的绑定地址。两者不相互推断。Compose 已为 Linux 配置 `host.docker.internal:host-gateway`。如果平台部署在另一台观测机，需自行把发现目录可靠共享给 Alloy，并将 advertise_host 改为该机可达的跳板机内网地址；本方案不自动跨机复制文件。

`port: 0` 让 HTTP server 在绑定时原子申请空闲端口；每个 Observer 都独立监听，不做“先探测空闲端口再重绑”。也可指定固定端口，冲突时在发压前失败。只需运行正常的 run 命令即可自动注册，无需手工编辑平台 JSON 或重启 Alloy：

```bash
# 两份配置使用不同的 saver.settings.path，例如 results/a.db 和 results/b.db。
uv run --extra observation perf-benchmark run deploy/run-a.yaml 2> deploy/observation/logs/run-a.log &
uv run --extra observation perf-benchmark run deploy/run-b.yaml 2> deploy/observation/logs/run-b.log &
wait
```

每个 Run 必须使用独立 SQLite 路径和日志路径；共享库会被 Saver 拒绝。监控目标属于 Run YAML，不从 executor 配置猜测、也不修改远端服务。新增 Run 不覆盖已有 Run 的发现文件。参数与目标的冻结快照保存在该 Run 的 observation measurement 中。

Alloy 在发现文件中附加 `benchmark_run_id`、`observer_id` 和 `observer_replay`；引擎原始标签和指标名继续保留。GPU 和引擎状态可能包含其他客户端产生的负载，这些标签表示关联关系，不能用于声称某个 Run 独占 GPU 或把共享服务指标重复求和。两次 Run 同时关联同一服务时会分别采集；高成本 Profile 应在独立诊断运行中开启。

## 4. 运维与验证

[observation/README.md](observation/README.md) 说明入口、发现文件生命周期、监控字段、日志、保留期和诊断排错。

```bash
docker compose -f deploy/observation/compose.yaml ps
docker compose -f deploy/observation/compose.yaml run --rm --no-deps alloy validate /etc/alloy/config.alloy
uv lock --check
uv run --extra observation pytest tests/observation
# 平台已经启动时，显式验证真实 Alloy/Prometheus/Tempo/Loki/Pyroscope：
PERF_BENCHMARK_OBSERVATION_STACK=1 uv run --extra observation pytest tests/observation
```

功能测试使用 mock 推理服务，不能替代真实 GPU、引擎和性能验证。正式验收应把六个后端的 CPU/内存/磁盘竞争纳入跳板机容量评估，或为观测后端提供独立机器；保持原有测试负载与指标定义做 on/off 对照，不能仅凭看板有数据认定测量不受干扰。

停机先让 Run 结束，再停平台：

```bash
docker compose -f deploy/observation/compose.yaml stop
```

停止不会删除持久卷。备份已结束 Run 的 SQLite、配置和平台持久卷，定期检查磁盘容量；不要在运行中的 SQLite 仅复制主文件而遗漏 WAL。Grafana 密码只在数据卷首次初始化时用于创建管理员，已有实例通过 Grafana 管理功能改密。`.env` 不提交到 Git。此部署没有公共互联网入口、租户隔离或高可用承诺；需要这些能力时由基础设施提供认证代理、TLS 和受管理后端。
