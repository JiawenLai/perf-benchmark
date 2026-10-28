# 真实服务 Observation 验证

此目录中的 `observation.py` 复用本项目的应用入口、Observer 子进程、自动发现和结果工作台 API。正式结果来自同一次 Run 的 SQLite/Parquet；GPU 和服务指标保留为外部诊断证据。脚本默认只生成配置，`--run` 才发送负载。它不启动或替换推理服务、Alloy、Prometheus 或 GPU exporter。

## 前置条件

- 一个已经验证能成功推理的 `turn-closed-loop` Run YAML；正文、tokenizer、模型名和协议保持该配置的真实设置。
- `uv sync --extra observation`，项目当前依赖已经包含 `aiohttp`、`prometheus-client`、PyYAML；不新增依赖。
- Alloy/Prometheus 已启动，且 discovery 目录被挂载到 `/etc/alloy/targets`。可复用 `deploy/observation/compose.yaml`、`config.minimal.alloy`。服务和 GPU 采用 5 秒抓取，工具采用 2 秒抓取。
- 从 Alloy 容器可访问 Observer 的 `advertise_host`，也能访问推理服务 `/metrics` 和 GPU `/metrics`。Mac Docker Desktop 对本机 Observer 使用 `host.docker.internal`。
- SGLang 启动时带 `--enable-metrics`；vLLM 在 OpenAI 服务的 `/metrics` 暴露原生指标。版本必须取实际镜像/进程版本，命令中的占位版本须替换。
- 远端 GPU exporter 必须真正给出 `DCGM_FI_DEV_GPU_UTIL`、`DCGM_FI_DEV_FB_USED`、`DCGM_FI_DEV_POWER_USAGE`，并有 `gpu` 标签。复用已有可用 exporter；部署新 exporter 使用 `deploy/gpu/dcgm.sh` 和兼容的固定镜像。

Windows Docker 如果使用 WSL 2，不可从“可以推理”推断“完整 DCGM 遥测可用”。NVIDIA 官方说明 WSL 的 NVML 查询仍有功能限制，包含 GPU 利用率；须保存实际部署日志与真实指标逐字段确认。缺少字段记不可用，不写零值，不通过自制映射将 `nvidia-smi` 输出冒充 DCGM 数据。

本轮 RTX 4070 Ti SUPER 的真实 DCGM exporter 已给出利用率、显存和功耗三个字段。Alloy → Prometheus 的只读 preflight 也已验证成功；原始指标和查询响应保存在 `.scratch/real-serving-2026-10-28/observation-after-name-negotiation/`，这不代表同一 Run 的 Observation 验证已经完成。

实测还发现 Alloy 默认的名称协商会令本次 SGLang `sglang:` 名称以 `sglang_` 写入 Prometheus。隔离配置在 engines scrape 中显式采用 `metric_name_validation_scheme = "utf8"` 和 `metric_name_escaping_scheme = "allow-utf-8"` 后，原生冒号名称查询恢复。前后证据分别保存在 `observation-before-name-negotiation`/`observation-after-name-negotiation`，缺失字段未被填零或以别的指标替代。最初直接 scrape 时 scheduler gauges 尚未出现，后续真实服务原生输出已出现，未因此重启服务或修改查询名称。

## 执行

先完成 SGLang 的跨工具比较和 normalization 验证，再运行以下独立诊断负载；完成后再切换 vLLM。不要与性能对比同时发压。

本次 Colima 已缓存官方镜像，采用隔离的两个容器复用原项目的三个 `discovery.file`/`prometheus.scrape` 契约：

```bash
mkdir -p .scratch/real-serving-2026-10-28/observation-targets
REAL_OBSERVATION_DISCOVERY_DIR="$PWD/.scratch/real-serving-2026-10-28/observation-targets" \
docker --context colima compose \
  -f benchmarks/real_serving_validation_2026_10_28/observation.compose.yaml up -d --pull never
```

Prometheus 为 `http://127.0.0.1:19090`，Alloy 为 `http://127.0.0.1:12346`；容器固定名 `perf-real-validation-prometheus`/`perf-real-validation-alloy`，卷属于独立 Compose project。Colima 中 `advertise_host` 使用 `host.lima.internal`，配置显式映射本次已核实的 Mac 虚拟网关 `192.168.5.2`。容器到 Mac HTTP listener 已做无负载连通性检查通过。这是本机 Colima 的验证环境配置，不能直接当作其他平台的网关。

容器到 Tailscale 目标的访问仍须独立核实；如 Mac 能连而 Colima VM 不能连，使用标准 SSH 本地端口转发暴露真实服务的 `/metrics`，例如两个已核实可达的转发端口 `host.lima.internal:30001`、`host.lima.internal:19400`。转发仅传输原始 HTTP，不生成或改写指标。脚本的 `--metrics-address`/`--gpu-address` 应填实际采集端点。

```bash
uv run --extra observation python benchmarks/real_serving_validation_2026_10_28/observation.py \
  --config /absolute/validated-sglang.yaml \
  --engine sglang --engine-version ACTUAL_VERSION \
  --metrics-address 100.113.93.11:30000 \
  --gpu-address 100.113.93.11:9400 \
  --prometheus http://127.0.0.1:19090 \
  --discovery-dir /absolute/repo/.scratch/real-serving-2026-10-28/observation-targets \
  --advertise-host host.lima.internal \
  --output /absolute/ignored-artifacts/sglang-observation \
  --run
```

vLLM 使用同一命令，将配置、`--engine vllm`、实际版本、端口和新输出目录替换。省略 `--run` 只准备，不检查服务也不发压。每次必须指定不存在的输出目录，失败不会覆盖或重试已有结果。

脚本把这一轮调度设置明确改成并发 1、45 秒、数据耗尽后循环，关闭请求 Trace；源 YAML 的相对路径以原 YAML 所在目录解释。该轮只验证诊断链路，不能用来证明 Observation 无性能开销，也不能与跨工具固定请求数的轮次混合统计。

## 验证与证据

| 环节 | 证据与判定 |
| --- | --- |
| 实际接口 | 保存服务和 GPU `/metrics` 原文、Prometheus preflight 响应；缺必需指标则停止，不发送负载 |
| 项目 Observer | 使用 `perf_benchmark.app.main.execute_config` 的同一生产应用入口，保留正式结果与子进程日志 |
| 发现 | 捕获项目真实生成的 `.benchmark.json`、`.engines.json`、`.gpu.json`，检查同一 Run ID；结束后检查自动移除 |
| 服务指标 | SGLang `sglang:num_running_reqs`/`sglang:num_queue_reqs`；vLLM `vllm:num_requests_running`/`vllm:num_requests_waiting` |
| GPU 指标 | 利用率 `%`、显存 `MiB`、功耗 `W`；按 `(instance, gpu)` 区分设备，保留采样时间、可用性、原因 |
| 产品读取 | 每 2 秒请求真正的 `/api/runs/{run_id}/monitor`，保存完整 JSON；要求 client/service/gpu 至少三次同时 available |
| 完整性 | 两个引擎指标和三个 GPU 指标均出现过可用样本；Run 成功退出；正式结果与诊断不互相替代 |
| 收尾 | 保存最终 coverage、monitor、trials、stages、metrics JSON，保留 `report.json` 汇总状态和失败原因 |

Prometheus 抓取本身是抽样：即使运行请求数恰为零，也可能是真实的两个请求间空闲，不单凭一个零值判定无负载。服务 counters 与正式 Turn 数可辅助检查负载时段；它们的计数边界不能未经核对就要求相等。`/monitor` 的资源范围为 Run 关联，不能声称某个 Trial 独占 GPU。

## TypeSafe：可以探索的离线判断

当前任务不增加 TypeSafe 网络调用或新依赖。TypeSafe skill 已读取；主代理已通过 Web 核实 System One、候选值抽取及置信度路由的一手文档。本轮只分析机会，未集成 SDK，也未向外发送数据集或错误样本。

1. **失败归因建议**：从已脱敏错误、HTTP 状态、阶段终态及明确缺失的前置条件中，选择“模型/协议不支持、数据格式、认证、服务不可达、客户端实现、未知”等窄类型，并附置信信号。规则负责检测事实，模型只给解释性候选；报告保留原始原因和人工确认状态。适合减少对各种服务错误文案的字符串判断。
2. **数据集适配建议**：离线读取列名和少量受控样本，推荐已有 normalization 与待核对字段；未知可拒答。代码执行原有 schema/tokenizer 校验，显式选择的 normalization 不被模型静默替换。
3. **嵌入式函数说明的候选定位**：ToolACE `_function_array` 当前扫描自然语言 system 中的 JSON 数组；如果未来支持无固定格式的新数据源，可以先用确定性 JSON decoder 枚举合法候选，再用语义选择候选。选完仍原样复制候选并执行 schema 校验，绝不生成或补造函数参数。当前官方 ToolACE 固定格式无需为此替换可运行实现。

不适合替换的部分：HTTP/SSE framing、JSON/schema 解析、角色/工具调用结构、token 数、时间戳、指标公式、窗口/分母、成功/失败终态、凭据脱敏校验和 GPU 身份校验。这些需要可复现的确定性事实，概率判断会破坏基准工具的测量契约。

## 一手参考

- [SGLang observability](https://github.com/sgl-project/sglang/blob/main/docs/docs/advanced_features/observability.mdx)：`--enable-metrics`。
- [vLLM Production Metrics](https://docs.vllm.ai/en/latest/usage/metrics/)：原生 `/metrics` 与运行/等待队列指标。
- [NVIDIA CUDA on WSL User Guide](https://docs.nvidia.com/cuda/wsl-user-guide/)：WSL NVML 的限制。
- [Grafana Alloy prometheus.scrape](https://grafana.com/docs/alloy/latest/reference/components/prometheus/prometheus.scrape/)：指标名称校验和 escaping 的正式配置。
- [TypeSafe System One](https://docs.typesafe.ai/concepts/system-one)：代码拥有工作流，模型提供窄类型的语义判断。
- [TypeSafe 候选值抽取](https://docs.typesafe.ai/cookbooks/pre_parsed_value_extraction_cookbook)：先枚举候选，再判断应选择哪个值。
- [TypeSafe 置信度路由](https://docs.typesafe.ai/patterns/confidence-routing)：按不确定性决定是否交由其他处理路径，阈值需要本项目数据验证。
