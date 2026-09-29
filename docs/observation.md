# Observation：可靠结果与尽力而为的诊断

Observation 是可选公共 Host，不是第九 Stage。优先级始终是测量准确性、客户端性能，再是观测及时性。
请求指标已经随 Metrics/Saver 批次在 Trial 内提交；观察者只读已提交结果，不触发额外 flush。

## 启用与查看

```bash
uv sync --extra observation
docker compose -f deploy/observation/compose.yaml up -d
uv run --extra observation perf-benchmark run examples/openqa-ollama.yaml
uv run --extra observation perf-benchmark run examples/openqa-ollama.yaml --tui
# 对已保存结果重建 Prometheus 聚合并补导符合采样策略的 Trace：
uv run --extra observation perf-benchmark observe examples/debug/results/openqa.db \
  --config examples/observation/observe.yaml
```

`run --tui` 在交互式终端启动独立 Rich Live 进程；配置未开启 Observation 时自动开启基础 Observer，
不会自动开启请求 Trace 或 GPU 采集。Observer 从 SQLite 已提交事实维护唯一运行快照，
通过仅本机可用的临时 Unix socket 供 TUI 约每秒读取；Prometheus/OTLP 继续使用同一个 Observer。
缺少交互式终端或 Observation 依赖会在发压前报错。现有 `perf-benchmark tui --url` 仍是 HTTP 工作台入口。

界面按 Trial 分别展示已提交 Turn 和 Attempt 终态计数。TTFT/TPOT/E2E 分位数是已提交样本的
固定直方图近似预览；`d` 展开 SQLite `MetricPoint` 正式值及窗口、单位、可用性和原因。
活动占用、writer 队列和进程资源来自低频诊断，过期时显示不可用，不把缺失样本解释为零。
标题中的“已提交记录读取”是 Observer 已读取的 SQLite change sequence 占当前 high watermark 的比例，
不是请求 Trace 采样覆盖率；旁边同时显示快照年龄、积压和通知丢弃数。
`q` 只关闭显示，Run 继续；`Ctrl+C` 取消 Run 并保存可用的部分结果。Live 关闭后 Console Exporter
打印 SQLite 权威终态报告。Observer/TUI 在运行中退出不会改判已经可靠保存的测试结果。

`g` 切换 GPU 面板，仅当 Run 启动前已配置 `observation.targets.gpu` 才能显示采集结果；
它不在运行中启停 DCGM。Observer 每 5 秒从 Prometheus 查询本 Run 关联的 DCGM 利用率、显存和功率，
区分目标未配置、尚无样本、样本过期和查询失败。可用 `--prometheus-url` 指定查询入口，
默认 `http://127.0.0.1:9090`。GPU 只属于外部诊断，不写入正式指标。

在 Run 配置顶层增加以下字段（不是任何 Stage settings）：

```yaml
observation:
  enabled: true
  trace_enabled: false  # 诊断时显式开启
  poll_seconds: 2
  page_size: 500
  sample_rate: 0.01
  slow_seconds: 10
  slow_spans_per_second: 20
  host: 0.0.0.0
  port: 0
  discovery_dir: /absolute/repo/deploy/observation/targets
  advertise_host: host.docker.internal
  otlp_endpoint: http://127.0.0.1:4318/v1/traces
```

Observation 默认关闭；启用后请求 Trace 仍默认关闭。Trace 关闭时不创建请求 TraceContext、不传播 Header、不构造或导出 Span，也不加载可选 Trace SDK；时钟锚点、基础采集和 SQLite 请求事实继续工作。

自动模式在 Saver 建库后、Scheduler 发压前完成子进程握手；缺依赖、端口冲突、
无效配置在发压前失败；开启 Trace 时，静态 `traceparent`/`tracestate` 冲突也在发压前失败。独立 observe 命令由用户显式启动，
不要求配置中的 enabled=true。自动模式和独立模式不可同时占用同一个 Prometheus 端口。
配置拒绝未知字段，正时间间隔、采样率 [0,1]、页大小 1–5000、端口 0–65535（0 为系统分配）；OTLP URL 不接受内嵌凭据。

标准跨设备方案见 [deploy/README.md](../deploy/README.md)：perf-benchmark 在跳板机运行，
推理服务与 GPU Exporter 在远端机器运行。Run YAML 的 `observation.targets.engines/gpu/profiles`
指定本次关联的监控目标；`discovery_dir` 相对 YAML 目录解析，并与 Alloy 挂载的目录一致。
Observer 直接绑定动态端口，就绪后原子发布独立文件；退出时撤销自己的注册，支持多个并发 Run。
固定端口仍会检查占用，多个 Run 必须使用不同 SQLite 路径。
`host` 是绑定地址，`advertise_host` 是 Alloy 可达地址；Docker 中访问跳板机不能使用容器 localhost。
完整字段、重放边界和异常清理见 [平台运维](../deploy/observation/README.md)。

Docker 入口分别为 `deploy/observation/deploy.sh` 和 `deploy/benchmark/deploy.sh`。
Observation 是一个常驻容器，六个服务进程共用一个后端数据卷；Benchmark 部署包含工具容器及独立只读 results 查询容器，
通过 `docker exec -it perf-benchmark bash` 进入后手动执行 CLI。
容器配置使用 `deploy/benchmark/run.yaml`：Observer 监听动态端口，公布 `perf-benchmark:<port>`，
平台 Alloy 从两容器共享的发现目录读取注册，通过私有 Docker 网络采集；不发布 Observer 动态端口。
SQLite 写入 Benchmark 自己的本地 Docker 数据卷，每 Run 使用独立路径，发现目录不是结果卷。
部署方式不改变 ObservationRuntime、ResultReader 或请求计时契约。
平台进程不属于 Benchmark 的 Python host/worker 进程树，资源竞争仍须纳入部署容量评估。

## Run 页面

入口为 `/d/perf-runs`。完整操作、查询接口、分页及时间语义见 [Run 统一观测](run-observation.md)。
查询服务独立于 Observer，直接通过 ResultReader 读取 SQLite；Observer 退出或诊断数据过期不会阻断正式结果与请求下钻。

## 唯一数据路径与所有权

```text
HTTP bytes / Engine → frozen MeasurementFact → bounded batch IPC
                                              ↓ result subprocess
                                  Metrics → immutable records → Saver
                                                              ↓
                                          SQLite WAL + transaction change index
                                                              ↓  read-only short pages
                            one observer subprocess → Prometheus / OTLP exporter
```

Observation 不为每个请求发送 IPC；可靠结果另走有界批量 IPC。主进程没有 OpenTelemetry SpanProcessor 或 SDK Span。公共 ObservationRuntime
持有一个 socketpair datagram 通道和一个显式 subprocess 入口；不 fork 活跃 event loop/数据库连接。
请求结果从 ResultReader 获取；Coordinator 显式管理 Observer 启停，不经过后台 Hook 通知生命周期。
CPU/RSS 由 Observer 的 psutil 在线程中采样，分别提供 Python host、子进程 workers（包括结果进程，
排除 Observer）、host+workers 同次采样合计和 Observer；新进程首个 CPU 区间 unavailable，RSS 合计
可能重复计算共享页。主进程每秒只测一次 loop lag，并调用公开的 `DiagnosticSource` 取得冻结 writer/load 诊断快照。
Metrics/Saver Host 通过 `enable_diagnostics()` 提供只读回调；Observation 不持有 writer、队列或提交接口。
时钟锚点通过 `SaverRuntime.write_run_measurement()` 写入，再由 Host 确认提交。
IPC 非阻塞、每条最多 4096 bytes，满时跳过并计数。每个 writer 的 processing/processed/batch_seconds
的语义如下：Metrics processing/processed 是父进程交接中/已确认的事实数，batch_seconds
覆盖完整交接；Saver queued 是父进程入口深度，processed/batch_seconds 来自结果进程最近一次
回应的已提交记录数/末次事务耗时，processing=0 表示回应时该事务已完成，不表示子进程此刻空闲。
Saver 计数包含在子进程内直接生成的请求结果。上述快照均为诊断；observer_sequence 才是
观察者读到的已提交进度。不要以 queued=0 推断所有请求结果已经提交。

运行期间观测进程退出不取消 Benchmark。Host 记录诊断并停止发送，不自动重启。
OTLP 失败只影响诊断导出；请求事实、既有 Metrics/Saver 队列过载及 writer 失败语义不变。
Run 收尾先提交 Metrics/Saver；Observer 继续追赶并保留最终 endpoint 至少 10 秒，父进程总等待最多 15 秒。
超时或未完成导出会报告 incomplete；等待均发生在请求测量区间之外。

阶段生命周期耗时独立于 Observation/Trace 开关，记录于 SQLite 的 Run `stages` measurement；
同页客户端模块显示起止 event 与单调耗时。它只在八个 Stage 的开始/终态记录，
不在请求/流式事件热路径增加计时。具体区间和重叠含义见 [Stage Event 与阶段耗时](run-observation.md#stage-event-与阶段耗时)。

## 时间线与指标

显式开启 `trace_enabled` 后，每个实际执行 Turn 一个 Trace，Attempt 是独立子 Span。重试共享 Trace ID 和 Turn Parent Span ID，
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
Observer 只在 Attempt Span 上把已提交的 model、实际报告的 prompt/completion/cached token 数
映射为适用的 `gen_ai.request.model`、`gen_ai.usage.*` 属性。请求画像没有协议及真实提供商身份，
因此不猜测 `gen_ai.operation.name` 或 `gen_ai.provider.name`；不导出正文。
非流式、非文本、缺 usage、单 token 等继续保留不可观测原因。ITL 仍来自既有 Metrics 统计；
不持久化原始 chunk 或输出正文。Trace 开启且 head-sampled 时，公共 Metrics 后台处理
为每个 Attempt 保存前 512 个输出时间戳；正式 ITL 仍使用完整原始样本。未采样请求
不保存该序列，错误/慢概要也不能补造它；截断后不恢复尾部 ITL 细节。

ClockAnchor 保存单调/Unix 时钟配对及配对区间误差。请求 duration 继续使用客户端原始单调时间；
Observer 仅把已有时间换算为 OTLP Unix nanoseconds。Run 内墙钟跳变不改变已有锚点或指标。
跨主机 Trace 展示要求客户端/服务器同步时钟；不得拿双方单调时间相减，或据未同步时间线推算网络耗时。

## SQLite schema 16 与增量读取

旧 schema 直接拒绝，没有 migration。measurement contract 为 standard-window-v8；
observation-v1 单独标识诊断契约。Run 的 observation measurement 保存 ClockAnchor 和冻结设置快照；
Attempt/Turn measurements 保存 result_ready_ns；开启请求 Trace 时另外保存 TraceContext。关闭 Observation 的数据库仍能增量查看指标，
但没有完整 Trace 身份/时钟锚点，独立 observe 不会事后伪造它们。

`ResultReader.read_changes(cursor=None, limit=500) -> ResultPage` 为公开读取接口。
ResultCursor 绑定随机数据库身份及提交 sequence；跨库或超前游标立即失败。ResultPage 含冻结 ResultChange、
下一游标、同一短事务内的 high_watermark 和 measurement_contract。
每项含 sequence、稳定复合 key、类型化 record、version（该身份最新提交 sequence）、run_id 和可选 trial_id。
`record: ResultRecord` 与 Saver 写入契约共用九种冻结记录，消费者通过 `isinstance` 分派，
不读取数据库表名或 SQL 列名字典。Attempt/Turn 变更必须提供 trial_id；嵌套 measurements、metrics、
usage 和 metadata 也冻结，计时字段由 `RequestSnapshot` / `TurnSnapshot` / `SessionSnapshot` 明确定义。
sequence 表示变更日志位置，不是完成时间或业务 ordinal；允许有间隙。

变更日志通过 SQLite trigger 与所属行在同一事务提交，只有 kind/key/sequence，不复制 payload。
schema 16 的最新版本复合索引只覆盖可变记录；不可变 Attempt/Turn 的 version 直接取自身 sequence，
减少随机 ID 的索引写放大。日志条目、游标顺序、提交水位和返回记录保持相同语义。
Attempt/Turn 终态不可变；相同规范化内容重交不新增事件，冲突 UPDATE 导致整个批次回滚。
Run/Trial/Session 等可变记录的新状态产生新版本；读取端允许从早期变更直接看到同一快照内最新状态，
所以进度消费者按版本合并，不重复累加可变状态。终态请求的统计不会因重复提交重复累加。
JSON 对象键规范排序保证重排键的同内容提交一致。

Reader 初始化时读取固定 schema 主键，页内按表批量取行并 JOIN Session 获得 Trial，遵守 SQL 参数上限；
同页重复身份只解码一次，仍逐项返回原 change sequence/latest version。读出同快照行后释放事务，
再做 JSON 解码、冻结与指标/Span 转换，页间没有常驻快照。积压时连续分页追赶，不每页睡 2 秒。
保留 WAL/checkpoint 策略；长读快照会阻碍 checkpoint，这也是短事务分页的原因。
[SQLite WAL](https://sqlite.org/wal.html)

## 采样、限制与恢复

开启 Trace 后，正常 Turn 按稳定 Trace ID 进行 1% head sampling；HTTP runtime 注入 W3C traceparent，重试采样一致。
错误/取消、达到固定慢阈值的 Attempt 额外导出客户端概要；重试结束的 Turn 概要也保留，供错误 Attempt 找到父 Span。
采样标志未开启的请求不能恢复已被服务端丢弃的细节，明确标注 server_details_may_be_missing。
没有在线 P99 阈值，也没有全量 tail-sampling 缓存。

未 head-sample 的慢概要额外受 slow_spans_per_second 预算限制，默认 20 Span/s。它限制的是 Span，
可能使慢 Trace 概要不完整；head-selected、错误和重试不受该预算限制，但仍受队列总限额约束。
主动预算采样计入 trace_sampled_out，不记为故障或改变正式结果；普通长输出不会无限抢占优先导出。

OTLP 不足一批最多等待 1 秒；达到批量阈值或字节预算一半时提前唤醒，不继续固定睡眠。
每批最多 256 Span；等待加正在导出总计最多 2048 Span、估计 JSON payload 8 MiB。
估计值由白名单字段长度保守计算，不再为估算完整编码 JSON；它不是 Python RSS 硬限，另外监测 Observer RSS。
普通/优先两队列共享总预算（含 in-flight），拥塞时 O(1) 淘汰普通样本；取批为普通样本保留机会。
导出在独立线程执行，SDK 在短超时内管理重试，不叠加应用重试循环；Alloy 管理后端重试。
网络不阻塞分页，所有淘汰/失败可见。
单页消费在构造 Trace 后让出 Observer 事件循环，让导出任务及时运行；不等待网络完成，
不因同步处理一整页而使导出任务饥饿。真实拥塞仍遵守总预算与可见的淘汰规则。
这里不用 SDK 私有属性，也不承诺 OTLP exactly-once；网络超时重试/补导可能重复，使用持久化稳定身份关联。
SDK 的公开 ReadableSpan/SpanExporter 允许从已经完成的事实构造和导出 Span。
[OpenTelemetry Python Trace](https://opentelemetry-python.readthedocs.io/en/latest/sdk/trace.html)

重启 observe 从 sequence=0 重建内存指标，完成追赶前 ready=0；独立 observe 的 observer_replay=1，
重建 counter 增长不能解释为新请求吞吐。自动模式不持久化消费游标，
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
- Run 结束后查询的 Span 丢弃与导出失败是聚合诊断计数，不能分配给某个请求；无样本不填零。
- 本地 Prometheus 保留 24 小时；Run/Trial labels 限于诊断部署。进程释放 sample 不删除 Prometheus 历史。
- Prometheus 收到一批结果的时间晚于请求完成，rate(completed_total) 不是精确请求完成时间轴的吞吐。

[Prometheus Histogram](https://prometheus.io/docs/practices/histograms/)、
[命名与 Label](https://prometheus.io/docs/practices/naming/)

## 推理引擎接入与验证界限

DCGM 与独立 Nsight Systems 诊断的 Docker/nerdctl 部署见 [GPU 部署](../deploy/gpu/README.md)。
`python -m perf_benchmark.app.nsight` 校验采集元数据与官方 stats CSV，向 Loki 写入有界摘要，
由同一 Grafana 的 Run 诊断看板展示。它是离线具体集成，不经过 Observer 或写入 Run SQLite。
原始报告保留为外部 artifact；摘要按 Run/host/时间窗关联，不伪造服务端 Span 或 kernel 因果关系。
Nsight Compute 报告不在该导入契约内。

当前本地只有 Ollama。vLLM/SGLang 预留 `http://<ip>:<port>/metrics`，默认 targets/engines.json 为 []。
Alloy 使用原生 Prometheus scrape，不从这些指标反推服务端 Span，不改 vLLM/SGLang Scheduler/Batch/GPU 埋点。
SGLang 需按版本启用 --enable-metrics；具体配置见[平台说明](../examples/observation/README.md)。
客户端已有 Trace Context 传播契约保留，服务端 Span 接入与 detailed tracing 验证留到后续。

未来验证父子关系时，先以 sample_rate=1 做少量功能请求：Alloy 同时接收客户端和服务端 Span，
Tempo 中 client Attempt Span ID 应为 server Span 的 parent，Trace ID 一致。
随后恢复 1% 并独立对照 vLLM tracing 开/关。没有服务端 Span 时不能声称全服务链路已验证，
即使客户端已完整覆盖 request.start 到 result.ready。

## 验收

最新性能证据见 [TTFT 夹具修复与 180 次验证](observation-ttft-2026-09-06.md)：
修正参考服务 GC 与 OTLP 共进程污染后，18 组配对比较全部通过；C1000 短输出 on/off TTFT P99 中位变化 −0.291%，95% 区间 [−0.708%, +0.479%]。该结论不等于每轮无抖动，单轮异常和实际平台同机资源竞争边界见报告。
平台功能与历史失败数据见 [Alloy 四信号验证](observation-alloy-2026-09-05.md)。
历史记录见 [原功能验证](observation-validation.md)和[原性能验收](observation-acceptance.md)。
功能实现不等于性能验收通过。

`tests/observation` 覆盖配置/身份/时钟、事务分页/回滚/幂等、跨进程运行中读取、OTLP 实际 protobuf、
重试/错误概要、头冲突、无 SDK 关闭路径、端口冲突、IPC 拥塞和导出有界性。
复用 HTTP/SSE/Attempt 与 Metrics 测试校验原始 bytes 计时、取消、非流式和不可观测语义。
性能使用 `benchmarks/observation.py` 的三组独立进程成对对照，不与 pytest/构建并行运行。
阈值：吞吐下降 ≤1%，P99 TTFT/E2E 增幅 ≤2%，并保留原 event-loop lag 等硬门槛；
至少 5 轮、交替顺序，记录全部单轮而非最好一次。基线失败或噪声无法区分门槛时只报告 inconclusive。
真实 vLLM 与 Docker Compose 的运行验证有独立前置条件，配置能解析不等于完整服务链或性能验收通过。

已有 Alloy/Tempo 时可显式运行真实 OTLP 后端集成（请求服务仍为 mock）：

```bash
PERF_BENCHMARK_OBSERVATION_STACK=trace uv run --extra observation pytest -q tests/observation/test_e2e.py
```

完整 Compose 已就绪时把变量设为 `1`，还会验证 Alloy 在 Trial 结束前采集请求指标并送入 Prometheus。
此测试会动态分配 Observer 端口并发布独立发现文件，供本机 Alloy 访问。
`tests/observation/test_stack.py` 另外验证引擎 metrics fixture 动态发现、OTLP 日志到 Loki 和真实 Alloy CPU Profile。

Trace 采样使用配置顶层 `seed`（默认 0）及 Session/Turn ordinal 派生，
同一输入与 seed 跨 Run 复现采样选择，同一 Turn 的重试共享采样决定。
Trace/Span ID 仍保留 Run 隔离身份；seed 不改变身份生成规则。

## 请求分析与外部证据

离线 HTML 对全量 SQLite 最终 Turn 和所有 Attempt 提供画像、覆盖率和预计算分组，独立于 Trace
采样。Trace 追加 `benchmark.request.*`、cached tokens 及其可用性白名单。外部引擎/DCGM dashboard
展示实例、配置版本、scrape age 与共享服务归属限制。详见 [请求分析](request-analysis.md)。

## 事件等待与采样期限

显示进程通过终端可读事件处理按键；Observer Host 通过子进程退出通知及时降级，
诊断采样仍按 1 秒期限执行。Trace 导出空闲时等待入队/关闭通知，首条进入后最多等待 1 秒组批，
满批提前导出；关闭会主动唤醒发送器并排空已接收的样本。
SQLite 增量补读、资源采样和快照刷新保留各自周期，不把可能丢失的 IPC 通知作为结果真值。
完整清单与保留理由见[事件通知审计](event-notification-audit-2026-09-28.md)。
