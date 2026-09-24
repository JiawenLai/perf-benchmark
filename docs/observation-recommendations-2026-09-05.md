# 观测体系评估与重构建议

日期：2026-09-05。本文保留实施前的设计评估；随后按确认范围建设 Alloy 四信号平台，服务端 Span 延后、引擎仅预留 /metrics。当前实现与实测结论见 [Alloy 验证记录](observation-alloy-2026-09-05.md)，以下“当前”指设计评估时的基线。

结论：保留 SQLite 权威结果、独立 Observer、标准 Prometheus/OTLP 接口。优先优化已有消费链路、补齐 Go 执行进程观测和服务端证据，再扩展四信号部署。Alloy 可以统一外部采集，不能替代本项目的测量与结果语义。

## 当前证据与验证边界

- `runtime/observation.py`：Observer 使用独立子进程；主进程低频发送非阻塞状态，关闭时不加载 SDK。故障不取消 Benchmark。
- `app/observe.py`：通过 ResultReader 分页读取已提交结果；CPU/RSS 只采样父 Python 进程与 Observer，尚未覆盖正式 Go executor。
- `integrations/observation_export.py`：已有稳定 Trace 身份、head sampling、错误/慢请求概要、Histogram、exemplar、有界导出队列与重建消费。
- `examples/observation/`：已经提供 Collector、Tempo、Prometheus、Grafana；Prometheus 同时配置抓取 vLLM。尚不能因此断言真实服务全链路验证完成。
- [旧 Observation 验收](observation-acceptance.md)记录未通过及 inconclusive；其中 Python full 路径的旧结果不能代表当前 Go 路径。
- [最新 Go 验证](go-execution-2026-09-05.md)记录正式执行路径的五场景、各三轮基础门槛通过，且总 CPU 存在取舍；不是新的 Observation off/on 五轮配对验收。
- [独立结果进程原型](result-process-prototype-2026-09-05.md)已有实验，性能未通过；不重复提出未经验证的 Metrics/Saver 全面进程迁移。

## 目标结构与职责

```text
压测执行：Python Scheduler/Engine + Go HTTP
  ├─ 原始时间与冻结事实 → Metrics → Saver → 唯一 SQLite
  │                                          ├─ ResultReader → 最终报告
  │                                          └─ ResultReader → 独立 Observer
  └─ 低频状态快照 / 外部进程资源采样 ────────────────────────┘

独立 Observer → Prometheus exposition / OTLP
推理服务       → 原生 metrics / 原生 spans / 结构化日志
GPU 与主机    → DCGM / 主机指标 / 采样 profile
                         ↓
               外部采集：Collector 或 Alloy
                         ↓
       Prometheus / Tempo / Loki / Pyroscope → Grafana

GPU 时间线深入定位：独立诊断运行中的 Nsight / PyTorch Profiler
```

Metrics 拥有公式、窗口与 unavailable；Saver 拥有可靠提交；ResultReader 拥有增量读取契约。Observer 只做派生和诊断采样，Hook 只承载既有低频通知；采集器管理网络路由、批量、重试和外部集成，不解释 Trial 或重新计算正式 TTFT。

保留八个 Stage，不增加 Observation Stage，不让服务端采集器进入 Benchmark 的请求生命周期。UI 的运行视图复用派生观测，最终报告复用 ResultReader。

Alloy 官方将其定义为带 Prometheus pipeline 和 Loki/Pyroscope 支持的 OTel Collector distribution。仅使用 metrics/traces 时保留现有 Collector 即可；确定部署四信号时，建议让 Alloy 替换 Collector，避免默认串联两套同职责采集器。应用仍只依赖标准出口，不绑定 Alloy 内部组件。[官方介绍](https://grafana.com/docs/alloy/latest/introduction/)

## 优先重构项

### P0：刷新验收基线并补齐资源归属

固定当前 native-go 生产源码，在同一负载下对照 observation off/on。分别记录 Python host、Go executor、Observer、采集器 CPU/RSS；同时记录同一时刻的进程组合 RSS，而非相加各进程历史峰值。

通过 Executor Host 的 worker 生命周期低频登记 Go PID，Observer 外部采样；不通过每个请求返回资源指标。`benchmark` 的旧 Python 资源指标应明确标注进程范围，不能解释为整个工具。

保持主进程 loop lag 诊断与正式性能 harness 分开：每秒探针不是高分辨率 P99 证据。

### P1：批量读取，缩短 SQLite 读事务

`plugins/saver/sqlite/__init__.py:62` 的 `read_changes` 每条 change 执行 PRAGMA table_info、主键 SELECT，并为 Attempt/Turn 单独查询 Session 对应 Trial。500 条请求记录的页面会产生约 1500 次逐条 SQL，另有页面查询。

建议使用 schema 已有固定表/主键信息，页内按 kind 收集 key 后批量查行，Attempt/Turn 同查询 JOIN Session。批量需遵守 SQLite 参数上限。保留原 sequence 顺序、同快照 high_watermark/version、跨库游标校验与短事务；在读出必要行后释放事务，再做不依赖连接的 JSON 解码与冻结。

保持 ResultReader 公开契约与事务 change index；不改成读 DuckDB、不由 Hook 重建请求结果、不加入第二份事实库。收益需要用读取 CPU、每页耗时、WAL/checkpoint 和端到端数据证明，当前只确认重复操作。

### P1：简化 Trace 编码、淘汰和重试

`integrations/observation_export.py:154` 在 offer 时 `span.to_json().encode()` 完整序列化以估算容量，实际出口又编码 OTLP protobuf。队列拥塞时在一个 deque 中线性查找并 remove 普通样本。

建议由白名单字段长度计算保守容量估计，保持 Span 个数和估计字节双限额；明确估计不等于 RSS 硬上限。普通与异常使用两个有界 deque，总预算包含 in-flight，淘汰普通样本为 O(1)，使用简单公平取批防止长期饿死。

应用层只保留语义优先级、短超时、有界缓冲、可见丢弃；核对 SDK 公开重试行为后，收敛应用自定义三次重试、SDK、Collector 的重叠责任，长期后端重试主要交给外部采集器。网络重试与补导不承诺 exactly-once。

### P1：慢请求采样预算

当前 `slow_seconds=10`，正常长输出超过 10 秒就进入优先概要导出，可能令默认 1% head sampling 对客户端出口的成本失去代表性；重试也额外保留。

保留稳定 head sampling；对慢请求增加明确的导出速率预算，慢阈值按测试预期解释，避免把所有正常长输出都叫异常。错误优先但也必须受全局资源限额约束；记录入选、导出、淘汰数量。不要为判断当前 P99 构建第二套在线公式。

所有正式请求事实仍留 SQLite，导出预算不改变样本分母。未 head-sample 的服务端细节不能由事后客户端概要恢复。不要默认启用 Collector 全量 tail sampling：服务端需先产生足够 spans，而且当前客户端 spans 要在 SQLite 提交后才到达，长流式/重试还会推迟父 Span，必须验证等待窗口与迟到策略。

### P1：运行状态与长期指标

当前 `_occupancy` 把非 active_sessions 的种类共用 `in_flight`；增加实时展示前，应按正式定义拆分 request_pending、in_flight_attempts、active_sessions、active_turns 的绝对值及所有者，测试准备、发送、重试和取消的数值轨迹。不得从可丢 Hook 的增减事件推算准确状态；涉及正式 occupancy 语义时同步合同、公式和行为测试。

Histogram 的 run/trial 标签适合有限诊断，但反复 Run 会在 Prometheus 保留期积累新序列；删除 exporter 内存样本不会删除后端历史。长期监控使用稳定低基数维度，Run 明细保留 SQLite，请求关联使用 exemplar。若保留 run/trial 时序，明确限定诊断保留范围与 series budget。保持 Attempt 与 Turn 分开、未完成样本不进入完成直方图、近似分位数与最终分位数分开。[Prometheus 命名与标签](https://prometheus.io/docs/practices/naming/)

Observer 重启从零重放会让 completed counter 再次增长；其 rate 反映提交结果到达，不能解释为原始完成吞吐。补导运行应标识为 replay，实时面板应过滤重建阶段。正式吞吐仍取 Metrics/ResultReader，不以 PromQL 重定义。

当前 exemplar 在 offer 前生成；队列丢弃可能形成找不到 Trace 的 exemplar。至少提供导出状态/丢弃解释，若改为确认导出后挂接，应验证 Histogram 的并发更新与桶关联，不能只靠 trace_id 存在声称后端可查。

## 服务端 Trace 模型

保留“一 Turn 一 Trace；重试为独立 Attempt；Run/Trial/Session 用属性关联”。不创建贯穿整场 Run 的超大根 Span。

客户端只记录自身可观测事件和原有指标。排队、prefill、decode 等阶段必须由服务器的真实埋点提供；server 的耗时数字属性不应被包装成不存在的子 Span。

Continuous batching 的请求和 batch 是多对多关系。请求保留自己的 Trace；仅在短时深入诊断中为 batch 执行建立独立 span，并对参与的采样请求加有界 Span Links。不要给每个请求复制整份 batch/GPU 时间，也不要把 GPU kernel 每步归为单请求独占。Links 数量限制及采样缺口必须可见。[OTel Span Links](https://opentelemetry.io/docs/concepts/signals/traces/#span-links)

服务端能力必须按实际版本验证。SGLang 官方文档已有 trace levels，并提供通过 ZMQ 把 span 创建迁入 exporter 进程的异步方式，原因包括同步创建的锁与线程开销；这支持本项目继续隔离观测消费，但不证明本项目开销已经合格。[SGLang tracing](https://docs.sglang.io/docs/references/production_request_trace)

## 组件补齐顺序

1. 当前 Prometheus + Tempo + Grafana + Collector：完成当前 Go 版本 off/on 验收以及真实服务端父子 Trace 验证。
2. 增加推理服务原生排队/KV cache 指标与 GPU 遥测。NVIDIA 环境优先现有 DCGM Exporter，其提供 Prometheus metrics；监控不能凭高 GPU 利用率直接断言 kernel 性能瓶颈。[DCGM Exporter](https://docs.nvidia.com/datacenter/dcgm/latest/gpu-telemetry/dcgm-exporter.html)
3. 若建立长期四信号部署，用 Alloy 统一外部采集；按实际问题接 Loki 与 Pyroscope。日志采用低频结构化事件及 trace_id 字段，不能把 request_id/trace_id 设为高基数 Loki 索引标签，也不逐 token 打日志。
4. Nsight/PyTorch Profiler 放在独立诊断运行；Profile 关联需匹配实例、时间窗和集成能力，不能把同时间段的进程 CPU 火焰图解释为单请求精确归因。事后在 Observer 构造 Span 不能自动产生执行进程当时的 span profile；精确关联需要采样发生时的活跃 Span 与 SDK 集成。[Pyroscope span profiles](https://grafana.com/docs/pyroscope/latest/configure-client/trace-span-profiles/)、[Nsight Systems](https://docs.nvidia.com/nsight-systems/UserGuide/index.html)

vLLM 官方明确 detailed traces 可能使用昂贵或阻塞操作；开启前必须检查部署版本并独立验证开销。[vLLM 配置](https://docs.vllm.ai/en/latest/api/vllm/config/observability/)。Collector tail sampling 的迟到决策与缓存行为见[官方实现说明](https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/tailsamplingprocessor/README.md)。

采集和存储后端优先放到独立观测主机；本地 Observer 仍靠近 SQLite，保持本地 WAL 短读。进程隔离不能隔离共享 CPU、缓存和磁盘竞争。

## 验收顺序

先保持最小端到端链路，再逐项增加。每步独立变更与对照，避免同时更换 Collector、修改采样和迁移执行边界导致无法归因。

- 语义：SQLite 结果/公式/单位/窗口/分母一致，重试、取消、非流式和 unavailable 正确。
- 可靠性：队列拥塞、网络阻塞、Collector 断连、Observer 退出不影响已提交事实；重放不重复聚合；关停如未追平明确 incomplete。
- 性能：当前 Go off/on 至少五轮交替配对；C32/256/1000、短长输出；保留吞吐下降不超过 1%、P99 TTFT/E2E 增幅不超过 2%、原有 loop-lag 等硬门槛。统计不收敛报告 inconclusive。
- 观测质量：完成到看板更新 P95/P99、SQLite backlog/读事务耗时/WAL 增长、Trace 丢弃、Observer/Go/主进程资源、正常请求实际采样比例。
- 真实链路：少量 sample_rate=1 请求验证客户端 Attempt Span 与服务器 parent/trace identity；再恢复低采样，独立对照服务端 tracing 开关。此验收不能用 mock 服务代替。

本轮未执行这些验收；它们是重构实施后的交付条件。
