# 四信号观测平台运维

独立 Docker 部署见 [部署入口](../README.md)。浏览器打开 `http://127.0.0.1:8088/` 进入 `#/dashboard` 平台概览。首页没有合成性能图。官方结果是 SQLite，入口是 `http://127.0.0.1:8088/#/runs`。本目录的 Grafana 是可选排查，不是结果事实来源，也不改变 `observation.enabled` 的默认值 `false`。首跑和 `deploy/benchmark` 不启动这里。

默认 **minimal**：

```bash
bash deploy/observation/deploy.sh up
```

minimal 只启动 Grafana、Prometheus、Tempo、Alloy。健康检查和 `up --wait` 只等待这四个进程。它不启动 Loki、Pyroscope，也不向宿主机发布 3100、4040、9999。指标、Trace 和 `/grafana/` 用这一档就够。

日志、pprof 和 Profile SDK 用 **full**。在同一个容器内额外启动 Loki 与 Pyroscope，并发布对应端口。各档位共用同一份镜像和数据卷。

```bash
bash deploy/observation/deploy.sh up full
```

仅使用工作台的 Run 资源诊断或 Prometheus 查询时，可显式选择 **direct**。

```bash
bash deploy/observation/deploy.sh up direct
bash deploy/observation/deploy.sh status direct
bash deploy/observation/deploy.sh logs direct
bash deploy/observation/deploy.sh stop direct
```

direct 只启动 Prometheus，只发布 9090，无需 Grafana 密码。Grafana、OTLP/Tempo、Loki 和 Pyroscope 由其他档位提供。direct 复用原有目标目录、Run 标签、Prometheus 地址和数据卷。benchmark 每 2 秒抓取，推理服务和 GPU 每 5 秒抓取。只用指标时保持 Run 的 Trace 默认关闭。在 Run 之间切换档位，避免切换时的采集缺口。标准 Benchmark 部署会探测 Grafana 和 Tempo 的就绪状态，工作台刷新或重新进入页面时会更新入口，无需重启 Benchmark。

`/-/ready` 表示 Prometheus 已可查询。首点还受目标发现与抓取周期影响，短 Run 可能结束后才出现首点，末次抓取也可能晚于 Run 结束。direct 省去了 Alloy 转发和发送端缓冲，Prometheus 停止或采集端点不可达时错过的样本不会补回。工作台按 Run 时间范围查询，缺少可用样本时保留缺失状态，正式结果仍从 SQLite 读取。

### 常驻共享 GPU 目标

多个 Run 使用同一个 DCGM 或 Ascend NPU Exporter 时，可在 direct 的目标目录中放一份部署侧配置，例如 `deploy/observation/targets/lab.shared-gpu.json`。

```json
[
  {
    "targets": ["gpu-server.internal:9400"],
    "labels": {"gpu_target_id": "dcgm-lab", "service_name": "dcgm"}
  }
]
```

每个 exporter 配置一个稳定且唯一的 `gpu_target_id`。ID 为 1–64 个字母、数字、点、下划线或连字符，首字符为字母或数字。非默认协议或路径可用目标标签 `__scheme__`、`__metrics_path__` 指定。部署侧负责启停目标，Prometheus 每 5 秒采集一次。Run 配置只绑定 ID。

```yaml
observation:
  enabled: true
  targets:
    shared_gpu: [dcgm-lab]
```

`shared_gpu` 与 Run 专属的 `targets.gpu` 互斥。并行 Run 使用同一 exporter 时，统一引用同一个 ID，避免重复注册同一端点。若同时采集 Run 自身指标，仍按部署说明设置 `discovery_dir` 和 `advertise_host`。工作台将共享 GPU 趋势和覆盖查询限制在所选窗口与实际 Run 的交集，按 Prometheus 样本时间判断是否在窗内。TUI 显示绑定目标的实时设备活动。并行 Run 可以看到同一设备的活动，缺测和过期继续单独显示。

| 需求 | 档位 |
| --- | --- |
| 工作台 Run 资源诊断、Prometheus 直抓 | direct |
| Prometheus 指标、Tempo Trace、Grafana 看板 | minimal |
| Benchmark 日志或 OTLP logs | full |
| pprof、Profile SDK（9999）或 Alloy CPU profile | full |

minimal 下 `/grafana/` 可以打开。启动时根据共用卷中的 Grafana SQLite 配置识别 full 档注册的 Loki 和 Pyroscope 数据源，再由 Grafana 移除这些配置。用户手动创建的同名数据源会保留。再次启动 full 会重新注册该档的数据源，日志和 Profile 的存储仍由对应后端管理。依赖 Loki 或 Pyroscope 的面板显示缺失，不把缺失填成零。Observation 未启动或只有 minimal 时，`:8088/#/runs` 上的官方结果仍然可读。

Full 的 Alloy 同时处理指标、Trace、日志及 Profile，使用 `memory_limiter` hard=1GiB、spike=256MiB，即 soft=768MiB；仅 Alloy 进程注入 `GOMEMLIMIT=768MiB`，在接近拒收边界前给 Go GC 一个软预算。Minimal 保持原 hard=256MiB、spike=64MiB、soft=192MiB，不额外注入该变量。Go 软预算不限制 RSS，也不是六进程容器的内存上限；宿主/容器仍需为其他后端与非 Go 内存预留资源。这是采集器资源供给配置，不改变压测指标或性能门槛。

`/-/ready` 或空 OTLP 请求返回 200 不能证明非空遥测可写入：内存超过 soft 时，接收器仍可就绪，但实际 Trace/log 批次会被拒收。维护后使用独立诊断身份提交一个不含正文的非空 Span，保存 accepted/refused/exporter counter 增量并从 Tempo 取回同一 Trace，才验证该数据通路；不绑定已有 Run，也不补记旧的丢弃或失败为成功。依据 [Alloy 1.19 memory limiter](https://github.com/grafana/alloy/blob/v1.19.0/docs/sources/reference/components/otelcol/otelcol.processor.memory_limiter.md)、[GOMEMLIMIT](https://github.com/grafana/alloy/blob/v1.19.0/docs/sources/reference/cli/environment-variables.md#gomemlimit) 和 [Go 内存软限语义](https://pkg.go.dev/runtime/debug#SetMemoryLimit)。

本目录是后端配置和看板的唯一来源，构建时复制到 Observation 镜像。
镜像固定 Grafana 11.6.11、Infinity 4.0.0、Business Table 3.6.1 和 Business Variable 4.1.0；后两者分别提供表内标签/分页和表旁筛选控件。升级时需要重建镜像，保持这些经验证的兼容版本组合。
模型、Run 专属 GPU 和应用 Profile 目标由 Run YAML 管理。常驻 GPU 的 `*.shared-gpu.json` 由部署侧维护。

Grafana 使用两个独立地址：`WORKBENCH_PUBLIC_URL` 是浏览器可访问的工作台 HTTP(S) origin，默认 `http://127.0.0.1:8088`；启动时由它设置 `GF_SERVER_ROOT_URL=<PUBLIC>/grafana/`。`WORKBENCH_INTERNAL_URL` 是 Observation 容器可访问的结果 API origin，默认 `http://results:8088`；所有结果查询目标和 Infinity `allowedHosts` 同时使用这个唯一地址。反向代理、宿主机端口或独立结果服务部署需要显式设置 INTERNAL，不能用修改 PUBLIC 来切换内部查询，也没有端口探测或旧结果库 fallback。两个地址都仅允许 HTTP(S) origin，可带有效端口和末尾 `/`，不能含凭据、其他路径、query、fragment 或空白；非法值在任何生成配置写入前使启动失败。

两张 dashboard 和 minimal/full datasource 模板保存在镜像 `/opt/observation/templates/`。启动 minimal 或 full 时，从模板重新生成 `/etc/grafana/dashboards/{runs,overview}.json` 与 `/etc/grafana/provisioning/datasources/perf.yaml`。切换 INTERNAL 后重建容器即可生成匹配的查询与白名单。已有 `/data` 卷继续保留后端数据。Prometheus、Tempo、Loki、Pyroscope 的原生连接、指标公式、查询参数和字段单位不受结果 API 路由切换影响。

例如已有可达的结果服务位于 `http://results.internal:9088`，在启动前设置 `export WORKBENCH_INTERNAL_URL=http://results.internal:9088`，再使用同一个 `deploy.sh up` 或 `deploy.sh up full` 入口。标准 Compose 会把该变量传给容器；未设置时使用默认值。PUBLIC 保持浏览器的原访问地址。

Benchmark 常驻工具容器将每个 Observer 的注册写入共享发现目录。采集经 Docker 网络进行，minimal/full 由 Alloy 抓取，direct 由 Prometheus 抓取。
平台只有一个容器，一个后端数据卷；已启动的进程使用各自子目录。浏览器工作台由 Benchmark 部署入口的 Nginx 容器承载，Grafana 3000 只在 Docker 网络内开放。下表的观测后端地址使用宿主机 IP；工作台默认仅绑定 loopback。

| 入口 | 跳板机地址 | 档位 |
| --- | --- | --- |
| 工作台与内嵌 Grafana | http://127.0.0.1:8088/ 默认 `#/dashboard`；官方结果 http://127.0.0.1:8088/#/runs | 工作台始终，`/grafana/` 由 minimal 或 full 提供 |
| Alloy 组件状态 | http://<host-ip>:12345 | minimal 与 full |
| Prometheus | http://<host-ip>:9090 | direct、minimal 与 full |
| Tempo | <host-ip>:3200 | minimal 与 full |
| OTLP HTTP / gRPC | <host-ip>:4318 / 4317 | minimal 与 full |
| Loki | <host-ip>:3100 | 仅 full |
| Pyroscope | <host-ip>:4040 | 仅 full |
| Profile SDK 接收端 | http://<host-ip>:9999 | 仅 full |

在工作台内切换“监控与排查”查看 Run 资源。启用 minimal 或 full 时，公开 `/grafana/d/perf-runs` 是 Run 列表，`/grafana/d/perf-run` 是单 Run 看板。登录和固定看板深导航保持在同一页面，管理员也使用公开 `/grafana/` 入口。CPU 的 100% 表示使用一核。`benchmark_total` 合计 Python host 与 worker，Observer 单独展示。无法观测时显示缺失。服务端原始 metrics、Profile 和客户端正式结果使用各自的指标口径。详见 [Run 统一观测](../../docs/run-observation.md)及[工作台说明](../../docs/workbench.md)。

推理引擎抓取使用 UTF-8 指标名协商，保留服务原生的 `sglang:`、`vllm:` 名称，查询用原名。minimal/full 在 Alloy 中设置，direct 在 `prometheus.direct.yaml` 中设置。`up=1` 只说明抓到了目标，不把这些样本写成客户端 TTFT、ITL 或 SQLite 分位数。

Docker 和 nerdctl 的 DCGM Exporter 入口见 [GPU 部署](../gpu/README.md)。

## 自动发现生命周期

每个 Observer 使用独立随机 ID，写入 `targets/<observer-id>.{benchmark,engines,gpu,profiles}.json`。写临时文件后原子替换，采集端通过 glob 发现多个文件。先绑定端口并追赶已提交 SQLite，再发布目标并向父进程报告就绪，最后才允许 Run 发压。注册失败属于启动失败。

Run 正常结束或取消时，Observer 追赶最终结果并保留 endpoint 至少 10 秒，随后撤销自己的目标。Observer 被 kill 时父进程在下一次诊断采样发现退出并撤销文件；父进程退出时存活的 Observer 检测父进程并自行结束。清理不修改其他 Run 的文件。运行中 Observer 故障只影响诊断，不使正式结果失效。

父子进程同时遭遇 SIGKILL、机器掉电或文件系统失效无法执行清理。重启后，**确认该目录对应的全部 Run/observe 已停止**，删除 targets 中残留的 `.json` / `.tmp` 再运行；不在仍有活跃 Run 时清空目录。运行时文件不进入 Git，也不是新的 Run 结果库。

独立重放使用 [observe.yaml](../../examples/observation/observe.yaml)：

```bash
uv run --extra observation perf-benchmark observe deploy/results/run-a.db \
  --config examples/observation/observe.yaml
```

stdout 就绪消息包含 `status`、`run_id`、实际 `port`。重放只注册 benchmark endpoint，并标记 `observer_replay=1`；不会把历史 Run 关联的远端服务重新当成实时负载来采集。Ctrl-C / SIGTERM 撤销注册。在线 Run 的 ready 指标表示是否追赶到已提交进度，并非请求吞吐。

## 目标字段与 Profile

三个目标列表都支持 `address`（必需，host:port）、`service_name`（必需）、`scheme`（http/https，默认 http）、`engine` 和 `model`（可选，转为 benchmark_engine / benchmark_model 关联标签，避免覆盖原始模型标签）。engines/gpu 还使用 `metrics_path`（默认 /metrics）。Profile 使用服务标准 `/debug/pprof/*` 接口，由 pyroscope.scrape 管理 profile 路径；不支持以 metrics_path 自定义 pprof 路径。

```yaml
targets:
  engines:
    - address: inference.internal:8000
      service_name: inference
      engine: vllm
      model: model-a
  gpu:
    - address: gpu.internal:9400
      service_name: dcgm
    - address: ascend.internal:8082
      service_name: npu-exporter
  profiles:
    - address: application.internal:6060
      service_name: application
```

配置拒绝 URL 凭据、查询参数及未知字段。TLS/认证属于 Alloy 的标准 scrape 配置与 secret 文件，不把凭据放在 Run YAML 目标里、labels 或 SQLite。地址和模型标签仍会作为诊断元数据保存。

昇腾节点需已运行 NPU Exporter，且采集端能访问其指标端点。工作台在「GPU / NPU」详情中选卡，Grafana 的「Ascend NPU」行可按来源与 NPU 编号筛选。指标与设备标签见[昇腾设备观测](../../docs/observation.md#ascend-npu-exporter)。

Profile 目标必须实际提供 pprof；仅填写配置不会让 Python、GPU 或推理引擎自动产生 Profile。SDK push 到 9999 是独立可选入口，SDK 自己管理 service 标签；远端 SDK 推送需基础设施提供可达的安全入口。只有 full 才让 Alloy 监听 9999，并向宿主机发布该端口。minimal 不发布 9999，也不启动 Pyroscope。

复用标准组件：[Alloy discovery.file](https://grafana.com/docs/alloy/latest/reference/components/discovery/discovery.file/)、[pyroscope.scrape](https://grafana.com/docs/alloy/latest/reference/components/pyroscope/pyroscope.scrape/)。Alloy 负责采集并 remote_write；Prometheus 不再重复 scrape。

## 昇腾 HBM 部署验收

对支持 HBM 的昇腾节点，先在 Exporter 的配置中开启 `hbm` 指标组，再把完整的 `/metrics` URL 放到 `deploy/.env`。多节点使用空格分隔，写在同一行。[开启 HBM 的部署步骤](../gpu/README.md#昇腾-npu-exporter)

```bash
OBSERVATION_ASCEND_HBM_URLS='http://ascend.internal:8082/metrics'
```

一键部署和 Observation 的 `up` 都会从 Observation 容器检查这些端点。每个端点都须有有效的 `machine_npu_nums`，同时为每张卡报告 AI Core 利用率和 HBM 已用容量。若指标缺失、只覆盖部分设备或端点不可达，命令报告失败。未设置该变量时跳过昇腾 HBM 检查。Run 仍通过 `observation.targets.gpu` 关联设备端点。

## 日志、存储与排错

将 Benchmark 既有异步 stderr 输出重定向到 `logs/*.log`，每 Run 独立文件；Alloy 文件采集转交 Loki。也可向 Alloy 发送结构化 OTLP logs。此方案不挂载 Docker socket；平台容器日志通过 `docker compose logs` 查看，避免为了采集日志授予宿主机 Docker API 权限。日志没有 Trace ID 时只能按 service/time 关联，不虚构请求级关联。

四个诊断后端的保留配置都是 **7 天（168h）**。minimal 不启动 Loki 与 Pyroscope，这两项保留只在 full 进程里执行。Grafana 自身不保存这些时序、Trace、日志或 Profile：

| 后端 | 数据 | 保留配置 |
|---|---|---|
| Prometheus | 客户端/服务/GPU指标和诊断计数 | supervisord.conf 的 `--storage.tsdb.retention.time=168h` |
| Tempo | 采样请求Span和输出事件 | tempo.yaml 的 `compactor.compaction.block_retention: 168h` |
| Loki | 日志 | loki.yaml 的 `limits_config.retention_period: 168h`，保留开启的 compactor |
| Pyroscope 2.2.0 | CPU等Profile | pyroscope.yaml 的 `limits.retention_period: 168h` |

Loki 的 `schema_config.configs[].index.period: 24h` 是TSDB索引粒度，必须保持，不是日志保留时间。Pyroscope 2.2.0 的v2保留配置由metastore执行；未配置时其源码默认31天，现在明确收敛为7天，部署后超过此期的Profile会进入清理。不是使用旧v1的compactor保留参数。

targets 会撤销，但后端数据按自身保留策略过期。清理按block/compaction周期执行，7天不是精确到秒的磁盘删除保证。SQLite正式结果独立保存，不受平台停机或诊断保留期影响，也不自动在7天后删除。已被旧策略删除的数据无法恢复。

配置在构建时复制进镜像；更新后用 `bash deploy/observation/deploy.sh up` 重建并重建容器，保留现有数据卷。只修改源文件或只 restart 旧容器不会替换镜像内配置。结果查询服务在 Benchmark 镜像里，诊断查询窗口是七天（168h），与上表保留一致。更新该窗口需要重建 Benchmark 镜像并重启 `results`；只重启旧容器不会换成当前镜像里的窗口。

按实测每日新增量规划7天数据、WAL/写入缓冲、压缩/清理临时空间；固定流量下，原一天的稳态数据预算约需扩大到七天量级，不能从SQLite每请求字节数推算这些后端空间。诊断采样和低基数标签策略仍保持；不要为了7天诊断向SQLite复制每个采样点。

保留机制参考：[Loki官方说明](https://grafana.com/docs/loki/latest/operations/storage/retention/)、[Pyroscope 2.2.0保留实现](https://github.com/grafana/pyroscope/blob/v2.2.0/pkg/metastore/index/cleaner/retention/retention.go)。

排错顺序：

1. Run 启动日志是否有 Observer ready 和实际端口；targets 文件中地址和 Run ID 是否正确。
2. Alloy `discovery.file.*` 是否发现文件；`prometheus.scrape.*` / `pyroscope.scrape.applications` 是否连通远端服务。
3. 查询 `up{job="perf-benchmark"}`、`up{job="inference"}`、`up{job="gpu"}`，按 `benchmark_run_id` 筛选。配置了目标但访问失败时 up=0，没配置时没有序列。
4. 查看 `bash deploy/observation/deploy.sh logs` 和 `supervisorctl status`。minimal 的状态里没有 Loki、Pyroscope；这不是故障。full 才应看到这两个进程为 RUNNING。确认卷可写、已发布的端口未占用、磁盘有空间。
5. 检查防火墙和容器路由；Observer 的 0.0.0.0 监听应只放行本机采集网络，不暴露到公网。

真实平台集成需要运行 Docker daemon 和整个 Compose；仅 YAML 解析与单元测试不能证明真实后端可用。已有性能证据见 [Observation 文档](../../docs/observation.md)，新机器需做独立负载对照。

请求 Trace 默认使用 `observation.trace_mode: benchmark`。日常采样使用 `observe`；完整请求诊断使用 `debug`。基础指标和 SQLite 查询不依赖 Trace 模式。`trace_export: false` 用于禁用 OTLP 导出的开销校准。

Grafana 只保留 Run 列表与 Run 单页。四个来源分区、完整统计与均值口径表、10 秒已提交时间桶和统计切换，见 [Run 统一观测](../../docs/run-observation.md#单页四个来源分区与已提交时间桶)。
