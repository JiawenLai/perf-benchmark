# Observation 改进计划与详细方案

日期：2026-10-19。状态：设计方案，尚未实施。

基于 [Beszel 对照研究](beszel-assessment-2026-10-19.md) 和当前工作区 `b21eb4fe0d82110ac71209682b7142e99c5c379a`。本方案优先解决已经确认的诊断正确性问题，再降低诊断开销；不将 Beszel 接入作为前置条件。

## 1. 建议实施什么

**建议完成三批功能改进，再做一次统一验收。** 不新增主机管理平台、数据库、Stage、依赖包或面向用户的配置层。

| 批次 | 目标与完整交付 | 优先级 | 依赖 | 完成后用户能看到什么 |
|---|---|---|---|---|
| A：设备身份 | GPU 来源身份、逐字段状态、TUI/Workbench/Grafana 来源展示同步修正 | P0 | 无 | 两台主机的 GPU 0 分别展示，不串台、不被指标名去重隐藏 |
| B：资源采样事实 | CPU/RSS 的采样时间、成员覆盖、失败原因，同一快照导出与 TUI 展示 | P0/P1 | 无；可与 A 分别实现 | 能区分真实零、首次采样、部分读取失败和采集器停滞 |
| C：诊断查询与展示 | 来源时间查询、有限时间网格、曲线缺口、旧值展示、HTTP 连接复用 | P0/P1 | A、B 的身份和时间契约 | 旧数据不会因刷新变新；多来源保留；连接与查询有明确上限 |
| 验收 | 行为测试、真实 Prometheus 集成、生产路径配对性能实验 | 必须 | 随各批执行，最后汇总 | 能说明修正了什么、资源成本如何、哪些环境尚未验证 |

A 是最适合首先落地的最小端到端改动。B、C 共同完成“采样来源 → 导出 → 查询 → 页面”的时效闭环，不能只改前端 stale 文案就声称完成。实际实施前重新核对分支、相关实现和未提交改动；本方案不假定当前本地基线就是远端最新版本。

以下工作暂不纳入：智能根因判断、MIG 拓扑、全局资产身份、离线资源补传、通用查询缓存、长时历史存储重建、替换 Grafana/PocketBase 集成。它们不是修复当前问题的必要条件。

## 2. 必须保持的责任分工

```mermaid
flowchart LR
    E[请求执行事实] --> M[Metrics] --> S[SQLite Saver] --> R[ResultReader]
    R --> W[正式结果视图]
    O[Observer 外部采样] --> P[Prometheus 诊断样本]
    D[DCGM / 推理服务] --> P
    P --> Q[应用层诊断查询] --> V[Workbench / Grafana]
    O --> T[LiveSnapshot / TUI]
```

- 正式请求事实、计时、统计分母和结果状态仍由原有链路管理。诊断错误不回写 Turn/Attempt，也不控制调度、重试或取消。
- 采样、HTTP 查询、图表构造不进入请求热路径；仍在 Observer 或结果应用中执行。
- 不修改 SQLite schema、Parquet 封存、七天明细及永久 summary 契约。
- 接口变化直接同步替换生产者、消费者、fixture 和文档，删除旧字段与旧分支；不做双格式兼容、迁移或静默降级。
- 诊断失败必须可见。零、缺失、过期、未配置、后端不可达不是同一状态。

## 3. A 批：统一设备身份，修正所有直接消费者

### 3.1 已确认的问题

[app/observe.py](../perf_benchmark/app/observe.py) 44–51 行使用 `UUID or gpu or instance` 作为设备键。上一轮离线生产函数探针已复现：A、B 两台机器均 `gpu="0"`、没有 UUID，最终得到一个设备，其身份来自 A、数值来自 B。

进一步检查发现两处消费者也需要同步处理：

- [DeskDiagnostics.tsx](../frontend/src/DeskDiagnostics.tsx) 237–241 行按 metric 去重，会隐藏同一指标的其他目标。
- [overview.json](../deploy/observation/overview.json) 的 GPU 变量按 UUID 枚举、GPU 查询按 UUID 过滤，不能因此保证无 UUID 设备可单独选择。

### 3.2 选定身份规则

**设备级身份固定为 `(instance, gpu)`，作用域限于一次 Run 的配置来源。**

| 输入 | 行为 |
|---|---|
| `instance`、`gpu` 都是非空字符串 | 可建立设备身份；编号不转换为整数 |
| 缺 `instance` 或 `gpu` | `invalid_identity`；计入本轮原因计数，不猜设备身份 |
| 相同 gpu、不同 instance | 两个设备 |
| UUID 在部分指标缺失 | UUID 只作可选元数据；不改变设备键 |
| 同一设备本轮出现两个不同的非空 UUID | 该设备 `invalid_identity`，不取首值或末值 |
| 同一设备、同一字段出现多条序列 | `duplicate_series`，即使值相同也不自动合并 |
| 指标数值与时间的来源标签不一致 | `unmatched_sample`；不靠顺序配对 |

`instance` 是 Prometheus 抓取后的来源标签，不要求 DCGM 原始文本自行输出它。`pod/container/modelName` 等标签不用于把一张 GPU 拆成多张；重复序列应显式暴露。

本批仅支持当前接入的设备级 GPU 利用率、显存、功耗。发现 MIG 实例标签时标记 `unsupported_scope`，不混入整卡记录；同批合法整卡记录继续可用。NVIDIA 的实例标签确实区分 GPU 与 GI，不能只用卡号聚合它们。[NVIDIA 实体标签说明](https://docs.nvidia.com/datacenter/dcgm/latest/reference/dcgm-exporter-metrics.html#entity-labels)

### 3.3 GPU 快照直接换成逐字段契约

| 层级 | 字段 |
|---|---|
| 设备 | `instance`、`gpu`、`uuid: string|null` |
| 指标集合 | `fields.utilization`、`fields.memory_mib`、`fields.power_watts` |
| 每个字段 | `value: number|null`、`sample_at_ms: number|null`、`sample_time_basis`、`availability`、`reason` |

此处 `sample_time_basis="prometheus_sample"`，只承诺 Prometheus 所保存样本的时间。显存字段可以有效而功耗缺失；一项新鲜不能为其他项背书。

每轮完整替换快照，不混入上一轮数值。`LiveSnapshot.view()` 在读取时按字段重新判断 15 秒时效，返回副本，不原地修改保存的快照。删除旧扁平 GPU 字段、旧 `id` 推断和设备整体时间替代字段时间的逻辑。

A 批先保持现有六次 GPU 查询，统一传入本轮 evaluation time，并严格校验身份。此阶段不声称两个 HTTP 响应是事务快照；C 批将其收敛为同次 PromQL 的数值和时间投影。

### 3.4 界面一起完成

- **TUI：** 显示 `instance · GPU gpu`；逐字段显示数值、缺失或过期，不只显示裸编号。
- **Workbench：** 删除按 metric 去重，使用稳定 `series_id`；标题展示指标与来源。现有预览序列上限保留，按目标与指标稳定选择，显示 `truncated`，不能将第一个目标解释成全局值。
- **Grafana：** 新增 GPU 来源变量 `gpu_instance`，将现有 `gpu` 变量改为在该来源下枚举 gpu 编号。GPU 面板使用 `instance` 与 `gpu` 筛选；UUID 留在图例或详情。现有 `instance` 变量属于推理服务，不能拿来当 GPU 来源变量。同步更新生成链接、fixture 和文档，不兼容旧 UUID 参数语义。
- 完整诊断中的设备级面板排除 MIG 实例序列；不改正式结果图表、Top 快照或已存在的可见性刷新。

**A 批验收：** 两主机同编号、无 UUID、部分字段无 UUID、冲突 UUID、重复序列、缺来源、MIG/整卡混合、单字段过期都得到明确结果；TUI、Workbench、Grafana 选择和显示同一来源。

## 4. B 批：把进程采样的“值、时间、完整性”作为一个结果

### 4.1 采样结果

[ProcessSampler](../perf_benchmark/app/observe.py) 已有外部采样、`oneshot()` 和 `(pid, create_time)`；这些保留。修改组级异常捕获方式，让 CPU/RSS 的覆盖分别计算。

| 层级 | 字段与含义 |
|---|---|
| 组 | `benchmark / workers / benchmark_total / observer` |
| 成员 | `membership=known|unavailable|not_applicable`、`expected_processes: int|null` |
| 采样时间 | `sample_started_at_ms`、`sample_finished_at_ms`，描述这一批外部读取的区间 |
| 每项指标 | `value: number|null`、`availability`、有限的 `reasons`、`observed_processes` |

CPU 差分继续使用 monotonic 时间；墙钟只用于展示和与诊断系统关联。时效使用采样开始时间，避免长时间采集结束后被包装成刚取得的样本。它也不是每个内核读取的精确时刻。

| 情况 | 必须的结果 |
|---|---|
| workers 成功枚举为空 | expected=0、observed=0，CPU/RSS 可为真实 0 |
| 子进程枚举失败 | expected=null，workers 与 benchmark_total 对应总量不可用 |
| 首次 CPU 样本、新 worker、PID 重用 | 建立新基线；CPU 不可用，RSS 独立判断 |
| 读取期间进程退出 | 保留本轮 expected，记录 `process_exited`；不把缺少成员的和标成完整值 |
| AccessDenied | `access_denied`；不能当作进程退出，也不触发 Run 收尾 |
| CPU 成功、RSS 失败 | 分别计算 observed 与可用性；有效 CPU 基线仍更新 |
| 部分成员成功 | 保留数量和原因，总量 value=null；不公开部分和冒充总量 |
| 已确认父进程退出 | 遵循既有 Observer 收尾，标记 `parent_exited` |
| standalone replay | benchmark/workers 为 not_applicable，Observer 自身仍可采样 |

`benchmark_total` 只在 benchmark 与 workers 的对应指标均完整时相加。覆盖数量仅表示本轮成功枚举的成员，不证明捕获了采样间隔内已消失的短命进程；RSS 总和仍可能重复统计共享页。

### 4.2 同一份快照导出，避免采集时间被刷新伪造

这是对上一报告的必要细化：`timestamp(perf_benchmark_resource)` 只能证明 Prometheus 取得该 Gauge 的时间。HTTP exporter 在线程中继续运行时，Observer 主循环可能已经停滞，此时新 scrape 仍能抓到旧值。

选择以下做法：

1. 保留现有 `perf_benchmark_resource{process,metric}` 数值名称和单位。
2. 为 CPU/RSS 增加 `perf_benchmark_resource_sample_unixtime{process,metric}`，值为外部采样开始时间，单位秒。
3. 增加有限的 `perf_benchmark_resource_available{process,metric}`、成员 expected/observed 数量。原因文本保存在 LiveSnapshot；Prometheus 不按异常原文或 PID 扩展标签。
4. 使用现有 `prometheus_client` 的具体 custom collector，从同一不可变资源快照生成数值、时间和可用性。采样在 scrape 之前完成，`collect()` 只读取快照，不执行 psutil、网络或数据库工作。[官方 custom collector 模式](https://prometheus.github.io/client_python/collector/custom/)
5. 快照发布采用短临界区交换引用；scrape 在同一临界区取得快照引用后立即释放。锁内不采样、不序列化、不等待 I/O，锁不进入压测主进程。

当前 `Telemetry.resources` 还承载 writer、loop lag 等低频诊断，不能另外注册一个同名 Gauge 而制造指标冲突。资源 collector 内分别保存进程批次与这些既有诊断值；`replace_process_samples(batch)` 只替换四个进程组的 CPU/RSS 及元数据，`set_diagnostic_value(...)` 更新其余值。删除旧 Gauge 的调用路径，不保留 `.labels().set()` 兼容 wrapper。

现有代码已经清理消失的数值 Gauge。新实现保留同样效果：available→unavailable 时不导出数值；仅导出本轮状态和有限元数据；恢复后发布新值。不能让旧数值、旧失败原因或旧组继续留在当前快照。

### 4.3 消费方式

- TUI 直接使用结构化结果，显示“CPU 首次采样”“已采样 2/3 个进程”“无法枚举成员”等明确状态。
- Workbench CPU/RSS 使用显式采样时间判断 freshness；时间缺失时 unknown，不能退回 scrape 时间让它变成可用。
- Grafana CPU/RSS 面板保留数值查询，并按实际采样时间与 availability 过滤当前有效值，避免 exporter 仍在线时持续画出冻结值。
- 不将采样原因写进正式 Metrics/Saver，不新增 Workbench 到快照 socket 的读取通道。

**B 批验收：** 用真实 CollectorRegistry 抓取结果验证“完整→部分→恢复”、采样循环停滞但 HTTP exporter 仍可达、数值和时间同代发布；同时覆盖进程退出、权限错误、初次基线、PID 重用和空 workers。

## 5. C 批：来源时间明确的诊断查询与图表

### 5.1 时间契约

删除含混的 `last_sample_ms` 语义，明确以下三种时间：

| 时间 | 含义 | 能证明什么 |
|---|---|---|
| `evaluated_at_ms` | PromQL 的评价格点 | 查询在哪个时刻求值 |
| `sample_at_ms`，basis=prometheus_sample | Prometheus 存储的样本时间，通常是 scrape 时间 | Prometheus 最近取得了该样本；不能证明硬件或 exporter 内部缓存刚更新 |
| `sample_at_ms`，basis=collector_sample | 我们显式记录的外部采样开始时间 | Observer 最近执行了这批采样；不是网卡/内核/硬件事件时间 |

时间来源由指标契约固定：CPU/RSS 使用 collector_sample；服务指标和设备级 DCGM 使用 prometheus_sample，清楚展示这一限制。writer/其他既有诊断也不自动升级为真实进程采样时间。

时效门槛在代码中固定，并随响应给出以便解释，不新增用户配置：CPU/RSS 4 秒，GPU 15 秒，服务和其他现有预览 30 秒。这是明确的诊断语义调整：Workbench CPU/GPU 原先统一 30 秒，改为与对应采样消费者一致。历史查看以选中结束时间判断，不以浏览器今天的时间判断。

逐点判断与摘要判断必须分开：历史曲线的每个格点使用自身 `evaluated_at_ms - sample_at_ms`；范围末尾摘要使用 `to_ms - sample_at_ms`。不能用窗口结束时间判断整段历史，否则早期正常点会被错误标为 stale。

### 5.2 同次查询返回数值和时间投影

当前 Observation 镜像固定 Prometheus `v3.2.1`。这个版本的 `timestamp` 会移除指标名，并且只有直接作用于裸 vector selector 时才专门保留样本时间。因此不能写 `timestamp(label_replace(selector,...))` 来先保存指标名，那可能重新得到求值时间。[固定版本求值实现](https://github.com/prometheus/prometheus/blob/v3.2.1/promql/engine.go#L1617-L1629)、[timestamp 实现](https://github.com/prometheus/prometheus/blob/v3.2.1/promql/functions.go#L1052-L1065)

选定方案：**每个资源组一次 PromQL 请求，在响应中同时返回数值投影与时间投影。**

- 数值投影使用现有白名单 selector，再注入保留标签 `perf_benchmark_projection=<原指标名>:value`。
- 时间投影先执行 `timestamp(具体指标 selector)`，再用 `label_replace` 注入 `perf_benchmark_projection=<原指标名>:stamp`。
- 对 CPU/RSS，时间投影读取 B 批新增的采样时间 Gauge 的值；不执行 timestamp 来替代它。
- CPU/RSS 的数值投影还必须在同次查询按对应 `available=1` 过滤，使用相同来源、process、metric 匹配；不能把 lookback 中的旧数值和本轮不可用批次的时间拼成有效值。可用性缺失即 unknown，不默认为 1。
- 各投影以 `or` 合并。PromQL 集合匹配忽略 `__name__`，因此值和时间两类投影都必须显式标识原指标与类型，避免多个同标签指标互相遮掉；多个指标按固定白名单生成分支，不允许用户传入 PromQL。
- 缺失或未知投影标签、原指标名与投影类型不一致、时间投影结构不符合约定时拒绝响应，不猜类型。

例如单个 GPU 指标的两种投影为：

```promql
label_replace(
  DCGM_FI_DEV_GPU_UTIL{job="gpu",benchmark_run_id="example-run",observer_replay="0"},
  "perf_benchmark_projection", "DCGM_FI_DEV_GPU_UTIL:value", "", ""
)
or
label_replace(
  timestamp(DCGM_FI_DEV_GPU_UTIL{job="gpu",benchmark_run_id="example-run",observer_replay="0"}),
  "perf_benchmark_projection", "DCGM_FI_DEV_GPU_UTIL:stamp", "", ""
)
```

这是服务端生成的固定表达式示例，不建立通用查询编译器。同次查询避免两次 HTTP 请求间新数据到达造成的明显配对漂移；不据此承诺底层硬件采样原子性。必须在仓库实际使用的 Prometheus 版本上验证同次求值的数值/时间对应关系。

配对键使用“原指标名 + 完整来源标签 + evaluation tick”。在配对完成后才截断显示标签；不能先截断为 160 字符再判断身份。重复键、冲突设备、缺时间、非有限数值、未来来源时间均显式不可用。未来时间给出 `clock_inconsistent`，不把负年龄截成零。

原生预览最多仍是三个资源组各一次请求；Observer GPU 可收敛为一次包含三指标的 instant 查询。每条原始投影最多 60 点，配对后的每条可见序列最多 60 点；单次 HTTP 解码前仍限制 4 MiB。投影会增加返回数据和 PromQL 工作量，不能仅凭 HTTP 次数下降宣称总成本下降。

### 5.3 小而具体的共享 Module

新增一个具体集成 Module：`perf_benchmark/integrations/diagnostic_queries.py`，集中处理上述重复的外部读取规则。

Interface 只保留三个实际入口：已有的有界 `get_json`，以及 `read_instant_samples`、`read_range_samples`。调用方注入已创建的 aiohttp Session、后端地址和固定指标描述；Module 不创建 Session，不控制 Run，不执行重试，不保存缓存。

它拥有：有界解码、固定投影生成、响应类型检查、标签与时间配对、有限数值检查。应用层拥有：可见指标选择、时效门槛、Run 时间范围、预览上限、展示状态。GPU 设备规范和 ProcessSampler 保留在 Observer 侧，不把具体设备规则搬入核心。

把现有 `results/observation.py:get_json` 移入该 Module，所有实际调用方直接修改导入，删除原实现；不留转发函数。Loki/Tempo 继续使用该有界 JSON 入口，不重写它们的查询业务。

这是为两个真实消费者消除重复时间解析，不增加 provider 接口、注册表、插件或通用诊断 SDK。新文件按具体外部集成职责更新 [代码规模分类](code-size.md) 的精确清单；公共生命周期仍按核心统计，不能借目录变化规避门槛。

### 5.4 HTTP 响应和图表契约

| 层级 | 字段 |
|---|---|
| 查询范围 | `from_ms`、`to_ms`、`step_ms`、`evaluation_count`；仍为所选范围末五分钟 |
| 序列身份 | `series_id`、metric、unit、完整目标身份与显示 labels |
| 格点 | `evaluated_at_ms`、`value: number|null`、`sample_at_ms: number|null`、availability、reason |
| 时间说明 | 每条序列的 `sample_time_basis`、`max_age_ms` |
| 当前/历史摘要 | 最后格点状态，以及单独的 `last_observation`；后者不能冒充当前值 |
| 覆盖说明 | 有效查询格点数/总格点数，以及 `truncated`；不叫原始采样覆盖率 |

继续使用现有 step 计算并显式返回完整 evaluation grid。将网格锚定在有效 `to_ms`：`count=floor((to-from)/step)+1`，首格点为 `to-(count-1)*step`，确保最后一个格点恰好是评价结束时刻且总数不超过 60；原始横轴范围仍保留 from/to。缺少结果的格点填 `value=null` 和 missing 状态，不能填零。后端整体不可达保留查询错误，不伪造成一整屏零值。

`series_id` 由规范化完整身份确定，不使用数组下标或只用 metric；不同来源即使显示简称相同也不合并。GPU 的设备级重复/冲突规则与 A 批一致。

图表规则：

1. 横轴固定为响应范围，保留头尾空白；不再用剩余有效点的 min/max 缩短范围。
2. 只有相邻且 available 的格点连线；missing/stale/unknown 中断线段，孤立点保留 marker。
3. 零按有效数值显示。最新格点不可用时主值为“—”，旧值仅以“上次观测 X，时间 Y”显示。状态明确标注为“截至所选结束时刻”；页面留有快照不代表之后仍然新鲜。
4. 同一来源样本被多个 evaluation tick 使用时，可以保留阶梯式评价曲线；tooltip/无障碍说明称“查询点”，不能称多次新采样。
5. 请求失败时即使 React Query 仍保存旧数据，也必须显示本次失败和旧数据时间，不能把缓存标成当前可用。
6. 保留可见区域加载、隐藏页暂停、终态停止刷新、Top 手动快照机制。此次不新增实时动画或刷新调度器。

## 6. HTTP 连接和任务生命周期

连接复用与 C 批一起完成，使用已有 aiohttp，不增加 HTTP 封装框架。

| 所有者 | 创建与关闭 | 范围 |
|---|---|---|
| Observer GPU loop | 在 loop 外创建 Session；取消 loop 并等待请求结束后关闭 | 只用于该子进程的 Prometheus 查询 |
| Results aiohttp Application | 在 `cleanup_ctx` 启动段创建，结束段关闭 | Prometheus/Loki/Tempo 的只读诊断查询 |

采用 `cleanup_ctx` 是为了使清理与成功初始化配对，避免创建失败后错误关闭未创建资源。[aiohttp 官方生命周期说明](https://docs.aiohttp.org/en/stable/web_advanced.html#cleanup-context)

- Workbench connector 总连接和同一 host 上限均为 12，覆盖四个资源面板查看者各三组并发查询；Observer GPU loop 上限 1。初始 8/4 预算在慢后端四人并发实测中发生排队超时，已据此修订。共享池还服务其他诊断入口，12 不保证任意并发组合都能返回，也不代表已验证最优。
- 提高并发预算会增加同时读取/解析响应的内存需求：12 个各 4 MiB 的响应对应最多约 48 MiB 原始响应内容，另有 JSON 对象和应用开销；它不是整个进程 RSS 上限，必须同时记录实测 RSS。
- 保留 Observer 查询总超时 3 秒、Workbench 请求总超时 4 秒；连接池等待包含在超时内。一次诊断操作也设相同外层 deadline，不能让多次串行子请求各自重新获得完整时间预算。[aiohttp timeout 定义](https://docs.aiohttp.org/en/stable/client_reference.html#aiohttp.ClientTimeout)
- GPU loop 继续 await 本轮完成后再等待五秒，不引入定时启动重叠任务。连接数上限不能被描述为整个 HTTP 服务的入站请求数上限。
- 一个请求中的失败分组可独立报错；取消时显式取消并 await 所有本轮任务，再归还连接。`CancelledError` 不吞为普通 unavailable。
- 不增加自动重试、不扩大超时、不缓存错误来掩盖后端不可达。服务下一次正常刷新自然重新读取。
- 稳定 Session 使用无状态 Cookie 策略；沿用不跟随诊断重定向的行为，避免不同后端在共享 Session 中产生额外状态。

不新增服务端缓存。只有真实测量表明多个查看者造成大量完全相同查询时，再单独讨论有界短缓存；缓存身份、时效和过期处理必须先有证据支持。

## 7. 文件与职责清单

| 文件/区域 | 计划修改 |
|---|---|
| `app/observe.py` | GPU 规范化、结构化进程采样、原子批次发布、GPU 查询生命周期 |
| `integrations/observation_export.py` | LiveSnapshot 新结构、逐字段时效、资源 custom collector |
| `integrations/diagnostic_queries.py`（新增） | 有界外部读取、数值/时间投影与严格配对 |
| `app/live_tui.py` | 新资源/GPU 契约、来源、部分覆盖、过期状态 |
| `app/results/monitor.py` | 固定指标描述、来源时间策略、完整网格、稳定系列身份 |
| `app/results/observation.py`、`http.py` | 共享 Session 生命周期及既有诊断读取调用方更新 |
| `frontend/src/DeskDiagnostics.tsx`、对应样式/fixture | 多来源、断线、完整时间轴、旧值与失败展示 |
| `deploy/observation/overview.json` | GPU 来源/设备筛选、CPU/RSS freshness 过滤与图例 |
| `docs/observation.md`、`docs/workbench.md` | 字段、时间含义、支持范围、显示规则 |
| `tests/core/test_code_size.py` | 仅在新增集成文件时登记真实职责，硬门槛不变 |

明确不计划修改：Executor、Scheduler、Metrics 公式、ResultReader 正式结果契约、SQLite schema、Rust HTTP 计时和正文生命周期。

## 8. 验证方案

### 8.1 行为测试，跟随每批完成

| 测试位置 | 核心场景 |
|---|---|
| `tests/observation/test_live_snapshot.py` | 多来源同 GPU 编号、缺/冲突 UUID、重复字段、MIG scope、单字段过期、旧值清理 |
| `tests/observation/test_resources.py` | 首次 CPU、新 worker、PID 重用、枚举失败、进程退出、权限、分指标覆盖、空 workers |
| `tests/observation/test_export.py` | 真实 CollectorRegistry 抓取：值/时间同代，不可用时删旧值，状态恢复，元数据集合不增长 |
| `tests/app/test_live_tui.py` | 来源显示、逐字段 unknown/stale、覆盖数量与原因、不把历史值当当前值 |
| `tests/observation/test_desk_diagnostics.py` | 投影配对、历史范围、完整网格、保留标签冲突、身份与字节/点数边界 |
| `frontend/tests/desk-diagnostics.test.tsx` | 多目标不隐藏、头尾空白、中间断线、孤点、零值、旧值、失败与切换范围 |
| `tests/observation/test_host.py`、`test_public_contracts.py` | Observer 启动/取消/关闭、ResultReader 公开路径、正式结果与诊断故障隔离 |
| `tests/observation/test_deployment.py`、既有浏览器测试 | Grafana 新筛选、无 UUID、多个来源、独立 HTTP 与真实页面行为 |

测试应穿过实际消费 Interface，例如 HTTP 响应、CollectorRegistry、TUI 输出或组件行为。不能只测试内部字典形状；不能删预算断言、增加 skip/retry 或放宽门槛来让测试通过。

### 8.2 真实 Prometheus 验证是必需的独立证据

使用仓库当前 `prom/prometheus:v3.2.1` 和独立临时数据目录，运行以下小规模集成场景：

1. 一个样本被多个 query_range 格点采用，证明 evaluation 与 sample 时间不同。
2. 旧样本仍处于 lookback 内：当前值必须 stale，而不是因新 evaluation tick 变为 available。
3. 同标签的不同 metric 经 timestamp 移除名字后仍能正确配对，且 `or` 不丢失任意值分支；同时验证 3 个 GPU、4 个服务指标和 4 组进程的 CPU/RSS，不能仅检查组级 available。固定投影表达式在该版本实际可执行。
4. 查询过程中持续入样、迟到样本和相同 eval 点：检查同次投影的读取关系，不将两个独立 HTTP 查询的结果冒充原子快照。
5. Observer 停止更新采样批次、HTTP exporter 保持可达：CPU/RSS 仍应按 collector 时间过期。
6. 双主机同 GPU 编号、某个字段缺失、目标中断与恢复：身份、缺口、来源状态一致。

普通单元测试 fixture 不覆盖 PromQL 引擎语义。没有该运行环境时记录“真实集成未执行”，不把此项标为完成；不得因此篡改已有测试的跳过策略。

### 8.3 性能与测量干扰分开验收

**查询成本实验：** 基线与候选使用同一 Prometheus、数据、目标数、五分钟范围、刷新频率和页面可见状态，分别测一个查看者、四个并发查看者、慢响应与超时。记录 `/monitor` p50/p95/p99、Results 应用 CPU/RSS、Prometheus CPU、响应字节、出站请求数、新建连接数、任务/FD 数是否持续增长。

**压测干扰实验：** 两组均使用生产 CLI 和同样的基础 Observer、查询负载，固定 `trace_mode=benchmark`。至少五组配对并轮换顺序，固定数据、调度、并发、时长、缓存状态与模型/fixture。比较客户端吞吐、TTFT/TPOT/E2E P99、loop lag、主进程与 Observer CPU/RSS，并核对事实数量、结果状态和 unavailable 分布。

特别注意：[observer_overhead.py](../benchmarks/observer_overhead.py) 的 off/construct/export 三组均启用基础 Observer，只隔离增量 Trace 开销；off 不等于不运行监控。实现核查进一步确认其委托的 client_saturation 手工构造运行组件，未通过生产 CLI；因此仅复用配对思路和有效性守卫，新的干扰实验必须直接运行生产 CLI，不能将该脚本或 Trace 三组结论当成此次诊断查询优化验收。

若为本次增加对照脚本，应单独记录 baseline/candidate 的查询条件；只有出现实际共享代码时才提取小型比较函数，不建立通用性能实验框架。

验收规则：保留现有硬门槛和所有失败、异常值；真实环境无法排除干扰时给出 indeterminate。性能收益只来自完整对照，不来自单次最好值、连接数下降或“Beszel 更轻量”的产品描述。新投影增加的数据量必须计入成本。

### 8.4 仓库检查与交付

各批相关测试通过后，执行 `uv lock --check`、`uv run pytest`；前端按现有脚本执行 typecheck、test、build、format:check，涉及真实界面时运行对应浏览器流程。真实模型 E2E 仅在服务与数据集前置条件满足时显式启用。

没有修改 Executor/Rust 时不额外跑其专项覆盖和 Rust 检查；若实现意外触及这些范围，应先收回范围，而不是将诊断改进变成执行器重构。

最终交付必须列出：新增/删除字段，实际变更文件，测试结果，真实集成结果，性能配对原始证据位置，未验收项。原始数据库、日志、性能数据留本地 artifact，只将紧凑报告与必要 fixture 放入仓库。

## 9. TypeSafe 与后续方向

TypeSafe 本轮不进入实现。身份、时钟、缺口、数值解析和可用性必须确定性处理。

完成上述诊断证据后，若用户确实需要“帮我判断下一步查什么”，再评估一个只读、按需调用的离线诊断功能：从固定排查方向中选择、允许证据不足、返回证据引用，校准误判与成本；不修改正式事实、不控制调度。当前不预建其 Interface 或配置。

Beszel 可独立承担实验室多主机运维；是否部署与这三批改进相互独立，不成为压测运行依赖。

## 10. 当前完成状态

用户授权“开始实现”后，A/B/C 三批功能已完成，字段替换、TUI/Workbench/Grafana、相关测试和文档已同步更新。最终相关专项 124 项在严格警告模式下通过，前端 167 项单元测试与浏览器流程通过，真实 Prometheus 3.2.1 的 11 项检查通过；全量严格测试另有一项基线也能复现的 CSV 资源警告失败，未忽略。

初始 8/4 连接预算在四人慢响应实测中发生排队超时，已修订为 12/12，并在隔离候选上重新执行五组 CLI 配对和 24 个查询成本场景。连接复用和慢场景完整率已验证；响应体与部分 CPU 成本上升，正式压测开销仍为 `indeterminate`，不能宣布性能验收通过。完整字段、证据、失败记录和未验收边界见[实施与验收记录](observation-improvement-validation-2026-10-19.md)。实现验收发生于提交前，后续交付以 Git 提交和 PR 记录为准。
