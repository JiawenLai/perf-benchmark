# Grafana 正式指标访问

## 默认 Run 看板显示什么

`Runs`（`perf-runs`）列出各次压测及其状态。点击一条记录进入 `Run`（`perf-run`），查看该次压测的请求、服务和资源曲线。所有压测共用这张详情看板，通过 Run ID 选择数据。

内置配置为 [`deploy/observation/overview.json`](../deploy/observation/overview.json)，UID 为 `perf-run`。默认刷新间隔为 5 秒、时间范围为最近 15 分钟；从平台 Run 链接进入时以链接携带的 Run 和时间范围为准。Trial、服务实例、GPU 来源和 GPU 编号默认选择 All；不同 Trial、实例和 rank 保留独立序列，不先合并其分位数。

「客户端趋势统计」默认选择 **mean（`am`）**，可多选 P50/P90/P95/P99、min/max 和 HM。HM 仅适用于请求 Prefill/Decode throughput。趋势桶明细使用同一选择器，同时保留速率和并发等指标的标量值。长时段多选统计遇到 80,000 点上限时，可减少统计项、缩短范围或选择单个 Trial。服务端常显的时延图仅查询 mean。查看服务端分位数时，展开「服务端分布明细」，再用「服务 Histogram 统计」选择需要的分位数。需要完整的正式统计时，可展开「测试后统计」或「全部正式指标」。

展开「2.5 · 分 DP 推理进展、调度异常与容器日志」可按 Run 和服务实例查看 vLLM、SGLang 的分 DP
队列、解码速率、生成停滞、时延和日志异常。设备温度、健康状态和 HBM 容量在「3.1 · Ascend NPU」。
详细配置和按 Run ID 回查脱敏日志见[Run 诊断说明](../deploy/observation/README.md#run-诊断与脱敏日志)。

默认展开区依次包含：

| 区域 | 面板内容 | 数据来源 |
| --- | --- | --- |
| 请求趋势 | Run 时间与状态；服务/GPU/客户端/Trace 采集状态；趋势与测试后结果说明 | Results API |
| 六项请求指标 | TTFT、TPOT、E2E、ITL、每请求输入 token、每请求输出 token。各自独立图表，默认 mean | Results API `/series`，已提交的 10 秒桶 |
| 负载补充 | offered/admitted/completed RPS 同图；输入/输出/总 token 速率同图；在途/首输出前/输出阶段并发同图；Session 到达率独立；请求 Prefill/Decode throughput | Results API `/series` |
| 服务端诊断 | 运行/等待/Grammar 队列、KV cache、TTFT、TPOT、E2E、排队时延、Prefill/Decode 阶段时延、输入/输出 token 速率 | Prometheus 中 vLLM/SGLang 原生指标 |
| GPU 与互联 | GPU 利用率、显存、SM/HBM 活跃度、PCIe、NVLink、功耗、温度 | Prometheus 中 DCGM 指标 |
| 压测客户端 | CPU、RSS、event-loop lag、在途/等待请求、writer backlog、writer batch duration | Observer 诊断指标 |
| 全部正式指标 | 所选持久化窗口的指标目录表，包括值、单位、可用性、原因和状态 | ResultReader `/metrics` |

默认折叠区提供：测试后完整窗口统计、请求筛选/时间线/列表、独立回答质量汇总与有界事实、所选请求及全部 Attempt/输出事件/Trace、输出事件估算与代理指标、趋势桶区间及样本数、服务端 ITL/请求长度/缓存/PD/Speculation/采集目标、客户端生命周期/持久化/日志/CPU Profile。日志与 CPU Profile 需要 full 部署。旧 Nsight 采集接口已移除，看板不再保留其失效入口。

正式分布表默认启用 n、eligible_n、AM、std、P1/P5/P10/P50/P90/P95/P99、min/max；均值页默认全部指标，保留 AM/TM/HM/TWM 的各自可用性。Trial 使用稳定 ID，避免单 Trial 响应隐藏名称后身份为空。

### KV 卸载

在 Run 看板展开 **2.2 · KV 卸载**，用「服务实例」选择对应的推理进程或存储服务。排查请求结束后内存持续增长时，先看 CPU 池里还有多少 KV，再对照同一时段推理机上 worker 的 RSS/PSS 或容器内存。「压测客户端」行的 RSS 属于发压进程。缓存池预分配、保留可复用块，都可能使两条曲线变化不同。DCGM 的显存和 Ascend NPU Exporter 的 HBM 只能提供设备侧对照。

| Connector 或后端 | 看板能读到什么 | 来源与范围 |
| --- | --- | --- |
| vLLM / vLLM-Ascend `OffloadingConnector` | CPU KV 驻留字节、驻留占比、活跃占比、读写 B/s | 引擎 `/metrics`。驻留包含可淘汰的热块，活跃占比只统计暂不可淘汰的块。Ascend 的 CPU 与分层 offload 复用上游管理器，能看到哪些指标取决于所用 vLLM 版本。[CPU 池计数](https://github.com/vllm-project/vllm/blob/main/vllm/v1/kv_offload/cpu/manager.py) · [Ascend 适配](https://github.com/vllm-project/vllm-ascend/blob/main/vllm_ascend/distributed/kv_transfer/kv_pool/kv_offload/native/npu.py) |
| `SimpleCPUOffloadConnector` | 锁定块数、等待写入完成的块数 | 引擎 `/metrics`。可淘汰的热块不计入锁定块；CPU、磁盘后端都可导出这组指标。仅凭块数无法求出全部 CPU 驻留字节。[上游指标定义](https://docs.vllm.ai/en/v0.34.0/usage/metrics/#simple-cpu-offload-connector-metrics) |
| 进程内 LMCache（如 `LMCacheConnectorV1`） | `lmcache:local_cache_usage` 给出本地缓存已分配字节。磁盘和远端各有一条曲线 | 启用 LMCache 指标的 vLLM `/metrics`，按上报的 worker 区分。[分配器实现](https://github.com/LMCache/LMCache/blob/v0.3.9/lmcache/v1/memory_management.py) · [LMCache 引擎指标](https://docs.lmcache.ai/production/observability/vllm_endpoint.html) |
| `LMCacheMPConnector`（含 LMCache-Ascend 多进程模式） | `lmcache_mp_l1_memory_usage_bytes` 给出每个 L1 的用量，`backend="dram"` 对应 DRAM | 单独注册 **LMCache Server** 的监控地址。多 L1 按 `l1_tag`、`backend` 读取；未标后端的旧序列只能解释为 L1 用量。[多 L1 指标](https://docs.lmcache.ai/mp/multi_l1.html) · [Ascend 对接](https://github.com/LMCache/LMCache-Ascend) |
| Mooncake Store（含使用 Mooncake 后端的 `AscendStoreConnector`） | `master_allocated_bytes` 与 `master_total_capacity_bytes`；AscendStore 引擎另有延迟释放块数 | 共享内存段的已分配字节和容量来自 **Mooncake master** 的 `/metrics`，覆盖其全部客户端。引擎侧的延迟释放块属于设备。[Mooncake 实现](https://github.com/kvcache-ai/Mooncake/blob/main/mooncake-store/src/master_metric_manager.cpp) · [AscendStore 指标](https://github.com/vllm-project/vllm-ascend/blob/main/vllm_ascend/distributed/kv_transfer/kv_pool/ascend_store/metrics.py) |
| `UCMConnector` + YuanRong | `ucm:yuanrong_dram_used_bytes` 与 `ucm:yuanrong_dram_capacity_bytes` | 由 UCM 从 YuanRong 资源日志上报共享 DRAM。看板要求同一报告进程为 leader 且已读到资源快照；需核对 `ucm:yuanrong_resource_log_last_update_timestamp_seconds` 是否持续更新。其他 UCM 后端有各自的指标。[资源日志采样实现](https://github.com/ModelEngine-Group/unified-cache-management/blob/develop/ucm/store/yuanrongstore/resource_reporter.py) · [UCM 指标定义](https://ucm.readthedocs.io/en/v0.9.1/user-guide/observability/metrics-reference/) |
| NIXL、Mooncake 点对点传输 | 直方图累计字节取 `rate`，得到传输 B/s | 引擎 `/metrics`。传输量可判断拷贝是否仍在进行；计算池中还剩多少 KV 需要额外的驻留指标。[NIXL 实现](https://github.com/vllm-project/vllm/blob/main/vllm/distributed/kv_transfer/kv_connector/v1/nixl/stats.py) · [Mooncake 实现](https://github.com/vllm-project/vllm-ascend/blob/main/vllm_ascend/distributed/kv_transfer/kv_p2p/mooncake/stats.py) |

原生 CPU 驻留字节的计算是 `vllm:kv_offload_cpu_cache_resident_perc × cpu_kv_cache_size_bytes`。后者是 `vllm:kv_offload_config_info` 的**标签**，该指标的样本值恒为 1。每个 PromQL 求值时刻按同一 Run、实例、模型和引擎匹配，保留 rank 等来源标签。只取单层 CPU 池或分层的 `0:primary`，Grafana 把容量标签转成数值再相乘。结果是已占用槽位的字节数，包含待写入块和块对齐开销。比如 4 GiB 的池驻留 25%，图上是 1 GiB。仅有旧版 `usage_perc`、缺容量或配置冲突时，驻留字节留空。已上报的零值会显示为 0。[vLLM 容量实现](https://github.com/vllm-project/vllm/blob/main/vllm/v1/kv_offload/cpu/common.py)

部分 Ascend 版本只能画活跃占比。例如校验过的上游提交 `65ada0c` 已定义读写活跃占比，尚无 `resident_perc`。部署时以所选版本实际导出的序列为准。[该版本的 CPU 指标](https://github.com/vllm-project/vllm/blob/65ada0c40e18d1100deee9c3deb351326a309e82/vllm/v1/kv_offload/cpu/common.py)

`MultiConnector` 走子 connector 实际导出的指标。每条序列保留来源，共享池从两个实例可见时也不相加。把推理实例加入 `observation.targets.engines`。使用 Mooncake Store 或独立 LMCache Server 时，将其监控地址作为另一个 target 注册，并在看板选择该实例。[MultiConnector 实现](https://github.com/vllm-project/vllm/blob/main/vllm/distributed/kv_transfer/kv_connector/v1/multi_connector.py)

### 推理宿主机内存、vLLM worker RSS 与 Pod 重启次数

在工作台新建测试时，展开「高级参数 → 服务监控」，在推理引擎地址栏中每行填一个采集器可访问的 URL。固定并发方法将该字段标为「推理引擎监控地址」，共享前缀预热方法标为「推理引擎 Metrics URL」。也可以在「设置 → 监控配置」的「推理引擎 Metrics 地址」中保存浏览器默认值。YAML 配置将这些来源加入 `observation.targets.engines` 列表。多个推理节点各填各自的地址。

```text
http://model:8000/metrics
http://inference-node:9100/metrics
http://inference-node:9256/metrics
http://kube-state-metrics:8080/metrics
```

打开该次 Run，展开 **2.3 · 推理资源与 Pod 状态**。「服务实例」默认包含全部地址，也可以单选某个 exporter。

| 图表 | 采集源 | 读数 |
| --- | --- | --- |
| 推理宿主机内存 | 推理节点的 node_exporter，读取宿主机的 `/proc/meminfo` | 每台主机的总内存 `node_memory_MemTotal_bytes`、可用内存 `node_memory_MemAvailable_bytes`、已用内存（总量减可用） |
| vLLM worker 进程 RSS | 能读取目标 worker 所在 PID 命名空间的 process-exporter | `namedprocess_namegroup_memory_bytes{memtype="resident"}`，每个进程独立一条曲线。共享页可计入多个 worker，RSS 也包含模型与运行时分配的其他内存 |
| Pod 重启次数 | 可访问的 kube-state-metrics `/metrics` | `kube_pod_container_status_restarts_total`，按命名空间、Pod、容器、Pod UID 和服务实例显示各容器报告的累计次数 |

换环境时，添加新环境的 kube-state-metrics 地址。图例显示所选时间范围内最后一次采样的次数。同名 Pod 重建后以新的 UID 显示。采到 0 次时显示 0，缺少采样时留空。 [kube-state-metrics 的 Pod 指标](https://github.com/kubernetes/kube-state-metrics/blob/main/docs/metrics/workload/pod-metrics.md)

process-exporter 需要给每个 worker 单独命名。下面的规则匹配以 `VLLM::Worker` 开头的进程标题，按 PID 和启动时间分组。把它放在通配规则之前，用 `-children=false` 排除子进程。其他 vLLM 版本可按实际进程标题调整 `cmdline`，保留组名格式。看板只显示同一来源的 `namedprocess_namegroup_num_procs == 1` 的组。指标缺失时图上留空。[process-exporter 配置与指标](https://github.com/ncabatoff/process-exporter#using-a-config-file) · [node_exporter](https://github.com/prometheus/node_exporter)

```yaml
process_names:
  - name: "vllm-worker:{{.PID}}:{{.StartTime}}"
    cmdline:
      - '(?i)^vllm::worker(_|[[:space:]]|$)'
```

### 多实例与多 GPU

服务实例、GPU 来源、GPU 编号支持 All 或多选；Trial 当前支持 All 或单个 Trial。服务查询保留实例、模型、engine/DP rank 等原生标签，不合并不同桶边界的 Histogram，也不平均实例分位数。完成原因、forward overlap 和请求状态在图例中区分。

GPU 以 `(instance, gpu)` 为身份，两个来源都含 GPU 0 时仍为两条序列。利用率、显存、SM/HBM、PCIe、NVLink、功耗、温度沿用相同筛选；桶明细下钻保留 GPU 来源。当前覆盖物理 GPU 的该身份契约，MIG 被排除，NPU 不在 DCGM 面板覆盖范围。

当前 Standard 目录提供 92 指标、331 个指标/统计组合；动态目录无白名单，按实际 Run/Trial/窗口返回全部已提交行，表格行数不固定为 331。运行趋势覆盖现有 20 指标、82 个指标/统计组合。长时段或多 Trial 选择全部统计可能触及每次 `/series` 的 80,000 点上限，需要缩短范围或选择单 Trial，不能合并分位数规避。

### 运行中曲线与测试后结果

六项请求曲线来自 Metrics → Saver → ResultReader 已提交事实，不经过 Prometheus Histogram。每个点是一段 `[开始, 结束)` 的 **10 秒桶**：按成功 Turn 的最终 Attempt 开始时间归桶；TTFT/E2E 单位为秒，TPOT/ITL 为毫秒。输入/输出 token 是服务端 `usage.prompt_tokens` / `usage.completion_tokens` 报告的每请求 token 数，正式单位为 `tokens`，图上轴标为 `tokens / request`，不是 token 速率。缺失 usage 保留不可用原因，不用字符数、输出事件数或零补齐。ITL 汇总原始输出事件间隔，不能解释成逐 token 的时间。

运行中曲线只包含已完成并提交的请求；长请求晚完成时回填原来的开始时间桶，历史值可以变化。曲线保留空缺和孤立样本，可点击查看桶边界、样本数及不可用原因。Run 收尾后，曲线仍是这些 10 秒桶；「测试后统计」读取独立的整体/稳态等正式窗口。不能平均各桶 P90 得到整体 P90，也不能用 Grafana 框选范围冒充重新计算正式窗口。失败和取消保留 partial，成功收尾后才标记 final。

服务端诊断来自另一组时钟边界和采样链路。均值使用 Histogram 的 `rate(_sum) / rate(_count)`，P90 使用 `histogram_quantile(0.9, rate(_bucket))`，按实例/rank 保留序列；其值受桶边界和 `$__rate_interval` 影响。Prometheus 官方说明了[桶分位数的估算误差及不可平均分位数](https://prometheus.io/docs/practices/histograms/)，Grafana 官方说明了 [`$__rate_interval` 与 scrape interval 的关系](https://grafana.com/docs/grafana/latest/datasources/prometheus/template-variables/#use-__rate_interval)。服务/GPU 未配置、未采到或过期时不能替代为正式请求指标。

Prometheus 查询中的 `${instance}`、`${gpu_instance}`、`${gpu}` 与 `${trial}` 使用数据源默认插值，保证单选或多选含点号的主机名时生成合法 PromQL 字符串。`${server_statistics:regex}` / `${statistics:regex}` 仍用于字段筛选，不将两类插值混用。

本仓库配置及 Results API 回归、历史 Run 的实际 Grafana 展示、隔离 mock 的多实例/GPU 筛选证据见 [监控与 Grafana 验证记录](monitoring-grafana-validation-2026-11-14.md)。历史部署与 mock 结果分别记录模板和版本边界，不代表本次候选已部署，也不代表实时发压或真实多机多卡验收。

## 回答质量（独立于性能指标目录）

启用 `response-inspector` 的 Run 在这一行显示累计异常回复数、自动判定数和待人工复核数。三个 Stat 从 `/api/runs/{run_id}/inspection-summary` 读取已提交的判定，支持 `trial` 筛选，覆盖整个 Run 或所选 Trial。尚无自动判定时，异常数显示等待、无自动判定或不可用。正式明细见 `/api/runs/{run_id}/inspections`。[正文采集与判定口径](../examples/response-inspector.md)

质量主开关默认关闭。启用后，`/api/runs/${run}/response-quality?trial=${trial}` 返回 `enabled`、质量阶段 `phase`、`quality_state` 和按检查器分组的 `items`。汇总中的 `expected_count` 是已提交 Attempt × 配置检查器的预期数；`recorded_count` 是匹配到这些 Attempt 的质量事实数。`missing_count`、`unmatched_count`、`error_count`、`not_applicable_count` 与 `inconclusive_count` 分别保留，不能算成通过。`complete_count` 表示完整检查，不等于通过。`reason_counts` 只含固定原因码及次数。没有检查记录不表示全部通过。

`/api/runs/${run}/response-quality-details?trial=${trial}&turn_id=<id>&attempt_no=<n>&checker_id=rules|judge&status=pass|fail|inconclusive|not_applicable|error&offset=0&page_size=50` 提供独立的已提交 Attempt 质量事实，返回 `items`、`total` 和分页信息。筛选参数可省略；单页最多 1000 条。每条包括身份、检查器版本与配置指纹、状态、完整性、`reason_codes`、`matched`、字符覆盖、检查耗时边界和可选分数，不含响应正文或 judge 原文。明细与请求明细同样在 Run 结束七天后失效；永久摘要仍可读取。看板的质量事实表只展示前 1000 条，需核对全量时按 `offset` 分页。

现有 Run 看板的「6 · 回答质量」展示结构化汇总和有界事实。质量 `fail` 不改变 HTTP 或请求执行状态；HTTP 成功也不代表质量通过。质量阶段与 `Run.finished_at`、性能窗口和性能指标目录分开，不要把质量计数作为吞吐或成功率公式输入。诊断面板不是正式结果来源，以上 API 来自 ResultReader 的 SQLite/归档事实。

Grafana 的 `benchmark-results` Infinity 数据源读取只读 Results 服务。Run 页面新增「指标目录结果」表，查询 `/api/runs/${run}/metrics?window=${result_window}`，保留每个已提交点的 `scope`、`scope_id`、`metric`、`statistic`、`value`、`unit`、`availability`、`reason`、`source` 和 Run 完整性 `state`。此表没有固定指标白名单；新增目录指标只要按正式结果链路提交，就能作为 Table 或 Stat 面板的数据。目录声明支持的统计项不保证每个窗口或 Trial 都已有观测值；查询实际持久化值，不用空结果推断零。

在 Grafana 中复制内置「性能测试 / Run」看板，使用新 UID 保存在已有数据卷。选择 Run 与持久化窗口（先查 `/windows`），再复制「指标目录结果」面板；Table 可按 `metric`、`statistic`、`scope_id` 过滤，Stat 选单个点并显示 `unit` 与 `availability/reason`。不要将不同 Trial 的分位数求平均。时间序列只对真正持久化了 10 秒桶的指标使用 `/series?metric=<name>&statistics=<stat>&trial=<id>&from=<unix-ms>&to=<unix-ms>`；查询按 `[start,end)` 相交取桶，80,000 条所选统计点以上返回错误。HM 仅用于请求 prefill/decode throughput。刷新会替换已回填的历史桶。

* `/metrics?window=overall`：正式 Run/Trial 快照，运行中为 `in_progress`，成功封存后为 `final`，失败/取消为 `partial`；仅终态生成的指标在收尾前可能没有记录。
* `/statistics?view=distribution_full|means_all|scalar|compare|groups|repetitions&window=<window>`：格式化的分布、均值、标量、比较、分组和重复实验；`/groups` 还提供结构化分组事实。
* `/windows`：实际持久化窗口、边界和可用性；选中的窗口未记录时保留 `not_recorded`，不改成零。
* `/series` 返回已发布的正式 10 秒桶，包含 `time`、`end_time`、`value`、`unit`、`availability`、`unavailable_reason` 和 `state`。运行中优先发布最新有变化的桶、最近成功请求的起始桶和最近的完成桶，每轮仍会回填最早的待更新桶。Trial 收尾会处理剩余的桶并更新最后一个并发桶。
* Prometheus/Tempo：客户端资源、服务和 GPU 诊断，来源与采样条件独立于正式结果。GPU 未配置、无样本、过期或查询失败应保持相应状态；不能回填为正式性能值。

下表从 Standard Metrics 目录生成，列出**支持的**统计项、正式单位和统一查询入口。每行的实际作用域/窗口以 `/metrics` 与 `/windows` 返回的已提交记录为准；`source`、`availability` 和 `reason` 是逐点事实，由 `/metrics` 原样返回。可用时机是「该点被 Metrics/Saver 提交之后」，并受 Run 状态的 `in_progress/final/partial` 限定。目录中的标量或仅收尾值不能冒充实时桶。若换用其他 Metrics Plugin，应以其实际提交结果核对目录能力声明。

| 指标 | 支持统计项 | 正式单位 | 作用域 / 窗口 | 来源、可用性与时机 | Grafana 查询 |
| --- | --- | --- | --- | --- | --- |
| `offered` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `admitted` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `succeeded` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `failed` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `cancelled` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `cancellation_rate` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `policy_cancelled` | `value` | `attempts` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `policy_cancellation_rate` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `success_rate` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `goodput_qualified` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `workload_rps` | `value` | `req/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `offered_rps` | `value` | `req/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `admitted_rps` | `value` | `req/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `completed_rps` | `value` | `req/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `pre_output_concurrency` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `output_concurrency` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `goodput_rate` | `value` | `req/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `goodput_percentage` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `total_prompt_tokens` | `value` | `tokens` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `total_new_prompt_tokens` | `value` | `tokens` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `total_cached_tokens` | `value` | `tokens` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `total_completion_tokens` | `value` | `tokens` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `mean_input_tokens` | `value` | `tokens/request` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `mean_output_tokens` | `value` | `tokens/request` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `workload_prompt` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `workload_new_prompt` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `workload_cached_prompt` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `workload_completion` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `workload_completion_per_gpu` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `workload_total` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `input_tokens` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `tokens` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `output_tokens` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `tokens` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `ttft` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `tpot` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max, twm` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `itl` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `e2e` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `turn_total_duration` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `time_to_last_output` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `response_drain` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `prefill_throughput` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max, hm, twm` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `decode_throughput` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max, hm, twm` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `effective_prefill_throughput` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `active_prefill_throughput` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `effective_decode_throughput` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `active_decode_throughput` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `effective_total_throughput` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `active_total_throughput` | `value` | `tok/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `effective_latency` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `output_tokens_per_event_estimate` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `tok/event` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `speculative_acceptance_proxy` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_duration` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_turns` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `turns` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_first_turn_ttft` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_subsequent_turn_ttft` | `n, eligible_n, am, std, tm, p1, p5, p10, p50, p90, p95, p99, min, max` | `s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `target_concurrency` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `target_active_sessions` | `value` | `sessions` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `attempts` | `value` | `attempts` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `retries` | `value` | `attempts` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `failed_attempts` | `value` | `attempts` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `cancelled_attempts` | `value` | `attempts` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `token_cache_observable_requests` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `token_cache_hit_requests` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `token_cache_observation_rate` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `token_cache_request_hit_rate` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `token_cache_token_hit_rate` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `prefix_cache_query_tokens` | `value` | `tokens` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `prefix_cache_hit_tokens` | `value` | `tokens` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `prefix_cache_hit_rate` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `successful_concurrency` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `actual_in_flight_concurrency` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `actual_active_sessions` | `value` | `sessions` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `reserved_sessions` | `value` | `sessions` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `sessions_started` | `value` | `sessions` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `sessions_completed` | `value` | `sessions` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `sessions_failed` | `value` | `sessions` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_completed_turns_total` | `value` | `turns` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_expected_turns_total` | `value` | `turns` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_incomplete_count` | `value` | `sessions` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `target_session_rate` | `value` | `sessions/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `actual_session_rate` | `value` | `sessions/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `target_request_rate` | `value` | `req/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `actual_request_rate` | `value` | `req/s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `scheduler_lag` | `value` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `scheduler_lag_max` | `value` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `window_duration` | `value` | `s` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_queue_delay` | `value` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `request_queue_delay` | `value` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_pending_depth` | `value` | `sessions` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `request_pending_depth` | `value` | `requests` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `drain_duration` | `value` | `ms` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `demand_limited` | `value` | `boolean` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
| `session_success_rate` | `value` | `ratio` | 已提交 Run/Trial 点；窗口由 `/windows` 确认 | `/metrics` 的 source、availability、reason；提交后 | `/metrics?window=${result_window}` |
