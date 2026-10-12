# 监控系统如何控制长期数据增长

研究日期：2026-09-30。范围：Prometheus、Grafana Mimir、Thanos、Grafana Loki、Grafana Tempo。仅引用各产品官方文档；`latest` / `tip` 是本次访问时的文档，不代表项目已经选用或部署了这些版本。本记录研究外部方案，不修改项目的结果事实、保留契约或实现。

## 直接结论

监控系统也面临长期数据增长。常见处理方式包括：在采集前把大量请求归入有限维度的计数和分布；控制标签基数与采集频率；压缩并合并存储块；把历史块放入对象存储；通过保留期删除旧数据；为日志和 Trace 选择过滤或采样。各措施解决的问题不同，没有一种能同时做到永久保存全部请求细节、零增长和任意精确重算。[Prometheus 概览](https://prometheus.io/docs/introduction/overview/)、[Prometheus 存储](https://prometheus.io/docs/prometheus/latest/storage/)、[Tempo 采样](https://grafana.com/docs/tempo/latest/set-up-for-tracing/instrument-send/set-up-collector/tail-sampling/)

关键差异是数据单位：典型 Prometheus 请求指标保存的是每个 scrape 时刻的累计 counter 或 histogram 分布样本；全量请求事实存储保存每次执行的身份、状态、计时等记录。前者的样本量主要由“序列数 × 采集次数”决定，后者的记录量主要由请求或 Attempt 数决定。这是数据模型的区别，不能从数据库名字推导可互换性。[Prometheus 数据模型](https://prometheus.io/docs/concepts/data_model/)、[Prometheus metric types](https://prometheus.io/docs/concepts/metric_types/)

## 1. Prometheus 如何减少写入规模

应用在每个请求完成时更新 `requests_total` 或 latency histogram，Prometheus 按 `scrape_interval` 读取当前指标值。例如一分钟发生十万次请求，若只有一个固定标签的 counter 且每 15 秒采集一次，正常稳定采集时一分钟约增加四个 counter 样本，不会为十万次请求各保存一行。该例是按官方采集模型推导的容量示意，不表示请求更新可以省略，也不保证采集中断、进程重启时仍能恢复完整请求事实。[Prometheus 入门：counter 与定时采集示例](https://prometheus.io/docs/tutorials/getting_started/)、[Prometheus 概览：不适合要求 100% 准确的逐请求计费](https://prometheus.io/docs/introduction/overview/)

Counter 保存累计数值；classic histogram 保存各桶累计数、总数和总和，它本身已经是请求观测值的聚合。Native histogram 把 count、sum 和动态桶放入一个复合样本，但样本大小仍与分布表示有关，并非一个固定成本的标量。保留这些指标不会恢复任意单个请求及其关联字段。[Prometheus metric types](https://prometheus.io/docs/concepts/metric_types/)、[Native Histograms 规范](https://prometheus.io/docs/specs/native_histograms/)

标签必须有界。每个不同标签组合都会形成独立序列，并增加 RAM、CPU、磁盘与网络成本。若把每次请求的 ID 放到指标 label 中，序列会随请求新增，前述规模优势会被破坏；这是官方基数规则在请求 ID 上的直接推论。有限协议、状态、模型等分组也要检查组合数量，不能把“每个维度分别很少”当成组合基数很小。[Prometheus instrumentation：不要过度使用标签](https://prometheus.io/docs/practices/instrumentation/#do-not-overuse-labels)

## 2. TSDB、保留期与 remote_write 的边界

Prometheus 把样本组织为两小时块，块内含 chunks、索引和 metadata；当前 head 使用 WAL 保护。Compaction 合并小块和索引，不等于把高频样本变成低频统计。官方容量近似为“保留秒数 × 每秒摄入样本数 × 每样本字节数”，平均 1–2 字节是其压缩样本量级，不能当成包含所有索引、WAL、head、压实临时空间及各种 histogram 的完整容量保证。[Prometheus 存储](https://prometheus.io/docs/prometheus/latest/storage/)

设稳定活跃序列数为 `S`，采集间隔为 `Δ`，保留时长为 `T`，则正常稳定采集下样本数约为 `S × T / Δ`。因此无限保留时仍近似随时间线性增长；启用有限保留期且序列数、采集频率、样本大小稳定后，存量才趋于有界。若标签持续新增或记录尺寸增加，即使保留期不变，容量也可能继续增长。这里是由数据模型与容量公式推导的结论。

Prometheus 提供时间和容量保留策略；两者同时设置时先触发者生效，旧块删除有周期和块边界延迟。`remote_write` 把摄入样本发送给远端，它扩大可使用的存储与分布式处理能力，没有把样本变少。发送端还存在队列和资源成本，远端必须独立配置保留策略。[Prometheus 存储](https://prometheus.io/docs/prometheus/latest/storage/)、[Remote write tuning](https://prometheus.io/docs/practices/remote_write/)、[Remote-Write 1.0 规范](https://prometheus.io/docs/specs/prw/remote_write_spec/)

## 3. Mimir：历史块移到对象存储，数据仍存在

Mimir 接收 Prometheus remote write，按租户以 TSDB block 保存时间序列，历史块放入 S3、GCS、Azure 等对象存储。块内仍有序列样本、索引和 metadata。这样把历史容量从单机磁盘转移到可扩展的对象存储，并用服务组件查询；没有消除历史数据本身。[Mimir 架构](https://grafana.com/docs/mimir/latest/get-started/about-grafana-mimir-architecture/)、[Mimir 对象存储配置](https://grafana.com/docs/mimir/latest/configure/configure-object-storage-backend/)

Mimir Compactor 负责块合并与 retention，旧块先标记删除，再经过延迟实际删除；对象存储 retention 默认关闭，必须明确配置保留期才删除过期数据。缓存、压缩、索引优化和冷热存储可以改变单位成本与访问代价；在仍保留全部数据的前提下，它们不会使总数据量停止增长。这是对架构和删除机制的推论。[Mimir Compactor](https://grafana.com/docs/mimir/latest/references/architecture/components/compactor/)、[Mimir metrics retention](https://grafana.com/docs/mimir/latest/configure/configure-metrics-storage-retention/)

## 4. Thanos：compaction 不等于 downsampling

Thanos Compactor 的 compaction 合并多个块并减少索引重复；downsampling 另行生成低分辨率块：raw 超过 40 小时可生成 5 分钟分辨率，5 分钟层超过 10 天可生成 1 小时分辨率。为了保留长范围计算语义，它保存多种聚合，而不是简单留一条均值。[Thanos Compactor](https://thanos.io/tip/components/compact.md/)

官方明确：downsampling 初衷是加快月、年等长范围查询；同时保留 raw、5m、1h 各层时可能约占 raw 的三倍空间。默认不配置各分辨率 retention 就永久保留。若让 raw 更早过期、较粗层保留更久，才可能降低长期容量，但过去的细粒度变化将无法放大查看。具体节省须按数据实测，不能把“降采样”直接等同于“总空间减少”。[Thanos downsampling 与 retention 说明](https://thanos.io/tip/components/compact.md/#%EF%B8%8Fdownsampling-note-about-resolution-and-retention-%EF%B8%8F)

## 5. P99 必须区分既定最终值与任意重算能力

预计算的 P99 不能通过普通平均或按样本数加权平均得到合并 P99。自建例子：A 有 100 个 1ms 请求，B 有 100 个 100ms 请求；各自 P99 为 1ms、100ms，平均为 50.5ms，但按最近秩定义，合并后 P99 为 100ms。官方同样指出，summary 的预计算 quantile 不能这样聚合。[Prometheus histograms and summaries](https://prometheus.io/docs/practices/histograms/)

Histogram 可以先合并兼容的分布，再计算 quantile。Classic histogram 的估计受桶宽限制，native histogram 受分辨率限制；这仍不保证得到原始逐请求观测值定义下的精确 P99。时间降采样和 histogram 的值域分桶是不同过程，不能用前者声称解决了后者的误差。[Prometheus histograms and summaries](https://prometheus.io/docs/practices/histograms/)、[histogram_quantile 函数](https://prometheus.io/docs/prometheus/latest/querying/functions/#histogram_quantile)

**既定最终 P99 不必依赖永久保留 raw 才能被再次读取。** 全部事实到齐后，可以按明确的窗口、分母、失败处理和 quantile 定义计算精确最终值，再保存该值及计算口径。这是数学与存储设计的推论，不是现有项目能力声明。删除 raw 后仍能读取该既定值，但会失去未预先保存的任意窗口、任意分组重算，以及逐请求审计；是否接受这些损失属于保留契约变更。只保存一个 P99 也不足以日后正确合并多个 Run。

## 6. Loki 与 Tempo 也需要明确取舍

| 系统 | 长期保存单位及机制 | 控制增长的方式 | 无法据此保证的能力 |
| --- | --- | --- | --- |
| Loki | 日志内容保存在压缩 chunk 中，主要索引 labels | 控制日志摄入量；Compactor 按保留期删除 chunks | 压缩或少建索引不代表每条日志消失；不能恢复已删除日志 |
| Tempo | Trace 数据以 immutable blocks 放入对象存储 | 配置 block retention；在 SDK/Collector/Alloy 等处选择采样策略 | 被丢弃的 Trace 不存在完整历史；不能用采样 Trace 代替全量请求事实 |

Loki 默认不启用 retention，日志可一直保存。启用后先移除索引引用，再延迟删除 chunk；对象存储 lifecycle 应与 Loki 的索引感知删除协调，不能任意提前删对象。Loki 只索引元数据降低了索引成本，日志内容仍需存储。[Loki 存储](https://grafana.com/docs/loki/latest/configure/storage/)、[Loki log retention](https://grafana.com/docs/loki/latest/operations/storage/retention/)

Tempo 配置中的 `block_retention` 控制历史 Trace 保留时长；`compacted_block_retention` 是旧压实块暂留窗口，不能当成业务数据保留期。采样则是决定哪些 Trace 保存、哪些丢弃：head 在较早阶段决策，tail 可观察多数 spans 后保留错误或长延迟 Trace。后者适合诊断，但这种按结果选取的集合本身就不代表全量请求分布。[Tempo configuration manifest](https://grafana.com/docs/tempo/latest/configuration/manifest/)、[Tempo sampling](https://grafana.com/docs/tempo/latest/set-up-for-tracing/instrument-send/set-up-collector/tail-sampling/)

由此可推导：100% Trace 摄入若长期全部保留，也会随请求数与每条 Trace 的 spans/属性体积增长；降到 10% 采样只是降低常数，不会使无限保留变成有界。随机采样可用于带误差的统计估计，优先保留异常的 tail sampling 可用于查根因；两者都不自动满足完整失败、重试、取消事实与精确全量分位数要求。

## 对全量请求 SQLite 增长问题的含义

不能因为监控产品能运行多年，就推论它们在同等语义下解决了“永久保存每次请求全部事实”的容量问题。它们通常从一开始就采用有限维度聚合，另以 retention、采样和对象存储管理不同信号。若需求保持完整全量事实，可以借鉴压缩、归档、按时间或任务管理存储生命周期与冷热访问；增长仍要计入容量预算。若需求只需要长期趋势或已计算的固定汇总，可以选择保留聚合并让 raw 过期，但必须明确丧失的重算和审计能力。

这些是后续设计讨论的可选方向。本记录没有建议把正式全量结果直接换成 Prometheus/Trace，也没有实施删除 raw、只保留汇总或更改 SQLite 保留期。
