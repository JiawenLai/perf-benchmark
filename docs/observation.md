# Observation：可靠结果与尽力而为的诊断

Observation 是可选公共 Host，不是第九 Stage。优先级始终是测量准确性、客户端性能，再是观测及时性。
请求指标已经随 Metrics/Saver 批次在 Trial 内提交；观察者只读已提交结果，不触发额外 flush。

## 启用与查看

```bash
uv sync --extra observation
docker compose -f examples/observation/compose.yaml up -d
uv run --extra observation perf-benchmark run examples/openqa-ollama.yaml
# 对已保存结果重建 Prometheus 聚合并补导符合采样策略的 Trace：
uv run --extra observation perf-benchmark observe examples/debug/results/openqa.db \
  --config examples/observation/observe.yaml
```

在 Run 配置顶层增加以下字段（不是任何 Stage settings）：

```yaml
observation:
  enabled: true
  poll_seconds: 2
  page_size: 500
  sample_rate: 0.01
  slow_seconds: 10
  host: 127.0.0.1
  port: 9464
  otlp_endpoint: http://127.0.0.1:4318/v1/traces
```

默认关闭。自动模式在 Saver 建库后、Scheduler 发压前完成子进程握手；缺依赖、端口冲突、
无效配置、静态 `traceparent`/`tracestate` 冲突在发压前失败。独立 observe 命令由用户显式启动，
不要求配置中的 enabled=true。自动模式和独立模式不可同时占用同一个 Prometheus 端口。
配置拒绝未知字段，正时间间隔、采样率 [0,1]、页大小 1–5000、端口 1–65535；OTLP URL 不接受内嵌凭据。

Grafana 默认入口 `http://127.0.0.1:3000`，首次登录为 admin/admin，请立即设置密码。
示例面向本机诊断，不是生产部署；Collector、Tempo、Grafana 是 SQLite 的派生消费端，不替代权威结果。
Compose 中 Prometheus 通过 host.docker.internal 抓取本机 Observer。Docker Desktop 下使用示例
observe.yaml 的 `host: 0.0.0.0` 才能被容器访问；这会开放监听地址，应配合主机防火墙。
Linux 可把 Prometheus 部署在宿主机，保持 Observer 默认 loopback，或显式配置可达的受限地址。

## 唯一数据路径与所有权

```text
HTTP bytes / Engine → frozen MeasurementFact → Metrics owner thread
                                              ↓
                              immutable result records → Saver owner thread
                                                              ↓
                                          SQLite WAL + transaction change index
                                                              ↓  read-only short pages
                            one observer subprocess → Prometheus / OTLP exporter
```

主进程没有 OpenTelemetry SpanProcessor、SDK Span 或逐请求 IPC。公共 ObservationRuntime
持有一个 socketpair datagram 通道和一个显式 subprocess 入口；不 fork 活跃 event loop/数据库连接。
其内置后台 Hook 只通知 Run 生命周期；请求结果从 ResultReader 获取，Hook 丢包不会丢失请求事实。
CPU/RSS 由 Observer 的 psutil 采样；主进程每秒只测一次 loop lag 并读取 writer 数值快照。
IPC 非阻塞、每条最多 4096 bytes，满时跳过并计数。每个 writer 的 processing/processed/batch_seconds
在已有 owner thread 更新；queued 是待处理深度，processed 是完成批处理的记录数，
observer_sequence 才是观察者读到的已提交进度。不要以 queued=0 推断写入已经提交。

运行期间观测进程退出不取消 Benchmark。Host 记录诊断并停止发送，不自动重启。
OTLP 失败只影响诊断导出；请求事实、既有 Metrics/Saver 队列过载及 writer 失败语义不变。
Run 收尾先提交 Metrics/Saver；Observer 继续追赶并保留最终 endpoint 至少 10 秒，父进程总等待最多 15 秒。
超时或未完成导出会报告 incomplete；等待均发生在请求测量区间之外。

## 时间线与指标

每个实际执行 Turn 一个 Trace，Attempt 是独立子 Span。重试共享 Trace ID 和 Turn Parent Span ID，
使用不同 Attempt Span ID。身份包含 Run 和 Turn，跨 Trial 不会串联为一条超大 Trace。

| 事件 | 所有者与含义 |
| --- | --- |
| request.start | HTTP 客户端发起调用前；不是网卡发包时间 |
| first_output / last_output | 有效协议输出对应的原始 bytes 应用读取时间；不是每 token 事件 |
| response.complete | 协议完成、失败或取消的既有边界；不等待 `[DONE]` 后的连接 EOF |
| result.ready | Engine 得到 Executor 结果后立即记录，先于 release、Hook、Metrics 和 Saver |

Attempt Span 到 result.ready 结束；Turn Span 覆盖生命周期和重试等待。已 admitted 但没有真正发送的
失败 Attempt 可以拥有生命周期 Span，却没有 request.start 事件。未 admitted 对象不虚构发送事实。
Trace 使用 Metrics 计算值、unit、availability、unavailable_reason、source 和持久化的 measurement contract，
不重新算 TTFT/TPOT/E2E。TPOT 是首次到最后输出区间与 token 数关联的指标，不创建“TPOT 执行阶段”。
非流式、非文本、缺 usage、单 token 等继续保留不可观测原因。ITL 仍来自既有 Metrics 统计；
不持久化逐 chunk 样本，也无法据关键时间点恢复完整 ITL 序列。

ClockAnchor 保存单调/Unix 时钟配对及配对区间误差。请求 duration 继续使用客户端原始单调时间；
Observer 仅把已有时间换算为 OTLP Unix nanoseconds。Run 内墙钟跳变不改变已有锚点或指标。
跨主机 Trace 展示要求客户端/服务器同步时钟；不得拿双方单调时间相减，或据未同步时间线推算网络耗时。

## SQLite schema 7 与增量读取

旧 schema 直接拒绝，没有 migration。measurement contract 仍为 standard-window-v4；
observation-v1 单独标识诊断契约。Run 的 observation measurement 保存 ClockAnchor 和冻结设置快照；
Attempt/Turn measurements 保存 TraceContext/result_ready_ns。关闭 Observation 的数据库仍能增量查看指标，
但没有完整 Trace 身份/时钟锚点，独立 observe 不会事后伪造它们。

`ResultReader.read_changes(cursor=None, limit=500) -> ResultPage` 为公开读取接口。
ResultCursor 绑定随机数据库身份及提交 sequence；跨库或超前游标立即失败。ResultPage 含冻结 ResultChange、
下一游标、同一短事务内的 high_watermark 和 measurement_contract。
每项含 sequence、kind、稳定复合 key、最新 values、该行的 version（该身份最新提交 sequence）。
sequence 表示变更日志位置，不是完成时间或业务 ordinal；允许有间隙。

索引通过 SQLite trigger 与所属行在同一事务提交，只有 kind/key/sequence，不复制 payload。
Attempt/Turn 终态不可变；相同规范化内容重交不新增事件，冲突 UPDATE 导致整个批次回滚。
Run/Trial/Session 等可变记录的新状态产生新版本；读取端允许从早期变更直接看到同一快照内最新状态，
所以进度消费者按版本合并，不重复累加可变状态。终态请求的统计不会因重复提交重复累加。
JSON 对象键规范排序保证重排键的同内容提交一致。

每页读完即释放事务再做指标/Span 转换，页间没有常驻快照。积压时连续分页追赶，不每页睡 2 秒。
保留 WAL/checkpoint 策略；长读快照会阻碍 checkpoint，这也是短事务分页的原因。
[SQLite WAL](https://sqlite.org/wal.html)

## 采样、限制与恢复

正常 Turn 按稳定 Trace ID 进行 1% head sampling；HTTP runtime 注入 W3C traceparent，重试采样一致。
错误/取消、达到固定慢阈值的 Attempt 额外导出客户端概要；重试结束的 Turn 概要也保留，供错误 Attempt 找到父 Span。
采样标志未开启的请求不能恢复已被服务端丢弃的细节，明确标注 server_details_may_be_missing。
没有在线 P99 阈值，也没有全量 tail-sampling 缓存。

OTLP 周期 1 秒，每批最多 256 Span；等待加正在导出总计最多 2048 Span、估计 JSON payload 8 MiB。
估计值不是 Python RSS 硬限；另外监测 Observer RSS。拥塞时先淘汰普通采样，异常队列也有上限。
导出在独立线程执行，短超时、有界次数重试与退避不会阻塞分页；所有淘汰/失败可见。
这里不用 SDK 私有属性，也不承诺 OTLP exactly-once；网络超时重试/补导可能重复，使用持久化稳定身份关联。
SDK 的公开 ReadableSpan/SpanExporter 允许从已经完成的事实构造和导出 Span。
[OpenTelemetry Python Trace](https://opentelemetry-python.readthedocs.io/en/latest/sdk/trace.html)

重启 observe 从 sequence=0 重建内存指标，完成追赶前 ready=0。自动模式不持久化消费游标，
不新增 Observer 数据库、Run JSON/JSONL 副本。正常未采样请求的指标仍全量保存在 SQLite。
Trace 白名单只含 ID、固定状态、usage token 数、指标描述及数值、时间/采样诊断；
不导出正文、异常原文、headers、任意 metadata 或 URL。

## Prometheus / Grafana 语义

- completed/ttft_seconds/tpot_seconds_per_token/e2e_seconds 按 run/trial/scope/status 分开；Attempt 与 Turn 不混算。
- unavailable 计数不填零延迟。默认面板过滤 succeeded，错误/取消另看状态计数。
- Histogram buckets 为 0.0001 × 2^k，k=0…20，额外 +Inf。运行中分位数只是“已完成样本、近似值”。
- metric_value/metric_available 暴露 Metrics 正式 Run/Trial/Comparison point，保留 window/statistic/unit，
  最终分位数不经过 Histogram，也不跨 Trial 求分位数平均。
- resource、observer_backlog/sequence/updated_unixtime/ready 和 trace_dropped/export_failures 表示工具状态。
  state_age_seconds 标记主进程状态过期；未知 CPU/RSS 删除 sample，不填零。
- label 不含 request/turn/session/trace ID、任意 metadata 或原始错误；Trace 通过 exemplar 定位。
- 已结束 Trial 的请求 Histogram/计数在追赶完成后的最后展示周期释放；正式结果仍可从 SQLite 读取。
- Prometheus 收到一批结果的时间晚于请求完成，rate(completed_total) 不是精确请求完成时间轴的吞吐。

[Prometheus Histogram](https://prometheus.io/docs/practices/histograms/)、
[命名与 Label](https://prometheus.io/docs/practices/naming/)

## vLLM 关联与验证界限

本轮只传播 Trace Context，不改 vLLM Scheduler/Batch/GPU 埋点。示例：

```bash
OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/protobuf \
OTEL_TRACES_SAMPLER=parentbased_always_off \
vllm serve /path/to/model --port 8000 \
  --otlp-traces-endpoint http://127.0.0.1:4318/v1/traces
```

vLLM 环境需安装其版本支持的 tracing 可选依赖。父采样保留客户端选中的请求；
不要默认打开 collect-detailed-traces，它可能引入昂贵或阻塞的操作。
当前本地源码依据为 `vllm-main/vllm/config/observability.py` 源码快照，无 Git 元数据。
WebSocket 长连接不能通过每次更换握手 Header 标识后续 Attempt：本轮 Duplex 只保存客户端概要，
如需服务端消息级关联应由具体协议适配器传递上下文。

验证父子关系时，先以 sample_rate=1 做少量功能请求：Collector 同时接收客户端和 vLLM Span，
Tempo 中 client Attempt Span ID 应为 server Span 的 parent，Trace ID 一致。
随后恢复 1% 并独立对照 vLLM tracing 开/关。没有服务端 Span 时不能声称全服务链路已验证，
即使客户端已完整覆盖 request.start 到 result.ready。

## 验收

功能验证见 [验证记录](observation-validation.md)，最新性能结果见 [合入后性能验收](observation-acceptance.md)：
**性能验收未通过**。功能实现不等于性能验收通过。

`tests/observation` 覆盖配置/身份/时钟、事务分页/回滚/幂等、跨进程运行中读取、OTLP 实际 protobuf、
重试/错误概要、头冲突、无 SDK 关闭路径、端口冲突、IPC 拥塞和导出有界性。
复用 HTTP/SSE/Attempt 与 Metrics 测试校验原始 bytes 计时、取消、非流式和不可观测语义。
性能使用 `benchmarks/observation.py` 的三组独立进程成对对照，不与 pytest/构建并行运行。
阈值：吞吐下降 ≤1%，P99 TTFT/E2E 增幅 ≤2%，并保留原 event-loop lag 等硬门槛；
至少 5 轮、交替顺序，记录全部单轮而非最好一次。基线失败或噪声无法区分门槛时只报告 inconclusive。
真实 vLLM 与 Docker Compose 的运行验证有独立前置条件，配置能解析不等于完整服务链或性能验收通过。

已有 Collector/Tempo 时可显式运行真实 OTLP 后端集成（请求服务仍为 mock）：

```bash
PERF_BENCHMARK_OBSERVATION_STACK=trace uv run --extra observation pytest -q tests/observation/test_e2e.py
```

完整 Compose 已就绪时把变量设为 `1`，还会验证 Prometheus 在 Trial 结束前抓到请求指标。
此测试会临时监听 `0.0.0.0:9464` 供 Docker Desktop 访问；不要与其他 Observer 同时运行。
