# Observation：可靠结果与尽力而为的诊断

## 回答质量的结果与观察边界

可选的回答质量检查有独立主开关，默认关闭。开启后，规则和可选 HTTP judge 的终态事实经原有 Saver writer 提交，正式汇总由 ResultReader 读取；Observation、Trace 和 Grafana 只提供查看路径，不承担检查或结果持久化。工作台测试结果页显示检查阶段、覆盖率、通过/不通过、无法判定、不适用、错误、缺失与未匹配计数。请求详情显示对应 Attempt 的有界检查事实。运行中显示的是已提交快照，尚未检查或缺失不能视为通过。

Results 服务的 `/api/runs/{run_id}/response-quality` 与 `/api/runs/{run_id}/response-quality-details` 分别提供汇总和有界明细；Grafana「1.6 · 回答质量」面板使用相同只读接口。筛选、分页和字段见[Grafana 指标访问](grafana-metric-access.md#回答质量独立于性能指标目录)。质量检查的收尾时间独立于 `Run.finished_at` 和正式性能窗口。外部导入的质量报告继续使用其原有入口，不与本功能的 Attempt 事实混合。

Observation 是可选公共 Host，不是第九 Stage。优先级始终是测量准确性、客户端性能，再是观测及时性。
请求指标已经随 Metrics/Saver 批次在 Trial 内提交；观察者只读已提交结果，不触发额外 flush。

官方结果和验收数字不在 Grafana，也不在 Cobalt `#/dashboard` 的流程示意图上。它们在 SQLite，由工作台任务中心 `http://127.0.0.1:8088/#/runs` 经 ResultReader 读取。打开 `http://127.0.0.1:8088/` 默认进入 `#/dashboard`。默认 Docker 入口 `bash deploy/deploy.sh` 同时启动采集器和同源 `/grafana/` 诊断看板。没有 Docker、诊断端口冲突、缺少 `observation` extra，或采集器 / OTLP 不可达，都不否定已经提交的官方结果；缺诊断不是压测失败。详见[用户手册第 5 节](user-guide.md#5-查看结果)。

## 启用与查看

Run 注册推理 Metrics 目标后，实时 Observer 按实例查询 vLLM / SGLang 的运行数、等待数、
解码计数和时延。可在 `observation.targets.engines[]` 中用 `dp_size` 声明该目标的预期 DP 数量。
停滞需要至少 120 秒连续样本，短 Run 可先查看已有的速率和时延。默认 Run 看板 2.5 区使用
当前 Run ID 与服务实例。日志来自有只读权限的可选 Kubernetes 采集机，
详见[Run 诊断与脱敏日志](../deploy/observation/README.md#run-诊断与脱敏日志)。

正式时间序列使用已保存的 10 秒 `[start_ns, end_ns)` 桶，按桶与查询区间相交返回；
迟完成的请求会替换历史桶值。`/series` 查询最多返回 80,000 条**所选统计项**，
超过上限明确拒绝，不静默截断。`prefill_throughput` 和 `decode_throughput` 的
`hm` 沿用正式分布公式；缺 usage、非正样本仍按原可用性规则处理。实时桶只代表
已提交事实，最终统计窗口独立计算，不能平均桶分位数或把仅终态可用的指标画作实时曲线。
Grafana 全目录查询见 [指标访问](grafana-metric-access.md)。

下面是要打开诊断时的命令。官方结果不需要这些步骤，也不需要把 `observation.enabled` 改成 `true`。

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
标题显示已读提交修订号与修订号差；差值不是未读请求数，不再显示记录覆盖率。
旁边显示快照年龄、通知丢弃与输出诊断消息发送/丢弃数。
`q` 只关闭显示，Run 继续；`Ctrl+C` 取消 Run 并保存可用的部分结果。Live 关闭后 Console Exporter
打印 SQLite 权威终态报告。Observer/TUI 在运行中退出不会改判已经可靠保存的测试结果。

`g` 切换设备面板，需要先配置 `observation.targets.gpu` 或 `observation.targets.shared_gpu`。
Observer 每 5 秒从 Prometheus 查询本 Run 关联的 DCGM 或 Ascend NPU Exporter 样本，
区分目标未配置、尚无样本、样本过期和查询失败。可用 `--prometheus-url` 指定查询入口，
默认 `http://127.0.0.1:9090`。GPU 只属于外部诊断，不写入正式指标。

DCGM 设备身份为 `(instance, gpu)`，UUID 只作可选元数据；两台主机的 GPU 0 不会合并。
利用率、显存和功耗各自保存来源时间、可用性和原因，逐字段超过 15 秒标为过期。
缺少身份、冲突 UUID、重复序列与 MIG 实例（`GPU_I_ID`、`GPU_CI_ID`、`GPU_I_PROFILE` 任一非空）明确标为不可用。
Grafana 使用 `gpu_instance` → `gpu` 编号筛选，设备面板排除 MIG；TUI 显示来源与编号。

在 direct 档位可让多个 Run 绑定同一常驻 GPU 目标。部署侧声明 `gpu_target_id`，Run 用 `observation.targets.shared_gpu: [dcgm-lab]` 绑定，与 Run 专属 `targets.gpu` 互斥。工作台将共享诊断限定在所选时窗与 Run 起止的交集，TUI 标记为共享设备实时活动。配置和生命周期见[常驻共享 GPU 目标](../deploy/observation/README.md#常驻共享-gpu-目标)。

采集覆盖依据所选时窗内 Prometheus 实际存储的 `up` 样本，包含窗口起止时刻。共享 GPU 使用所选时窗与 Run 起止的交集。窗口内同时有 `0` 和 `1` 时显示「部分采集失败」，空窗口显示「无样本」。状态描述已存储样本的抓取结果，图表按查询步长显示预览。自定义 Prometheus 后端需使用 Prometheus 3 的范围选择器语义。

在 Run 配置顶层增加以下字段（不是任何 Stage settings）：

```yaml
observation:
  enabled: true
  trace_mode: benchmark # benchmark / observe / debug
  trace_export: true    # false 仅用于分离埋点与导出开销
  # gen_ai_provider: vllm  # 按实际提供商填写，省略时保留原有 Trace 语义
  gen_ai_token_metrics: false # 置为 true 时要求显式配置 gen_ai_provider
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
正式收尾时，Observer 优先读取已提交的结果并排空诊断数据。发现注册清理失败时记录诊断异常。Run 终态由正式执行结果决定。
配置拒绝未知字段，正时间间隔、采样率 [0,1]、页大小 1–5000、端口 0–65535（0 为系统分配）；OTLP URL 不接受内嵌凭据。

标准跨设备方案见 [deploy/README.md](../deploy/README.md)：perf-benchmark 在跳板机运行，
推理服务与 GPU Exporter 在远端机器运行。Run YAML 的 `observation.targets.engines/gpu/profiles`
指定本次关联的监控目标；`discovery_dir` 相对 YAML 目录解析，并与采集端挂载的目录一致。
Observer 直接绑定动态端口，就绪后原子发布独立文件；退出时撤销自己的注册，支持多个并发 Run。
固定端口仍会检查占用，多个 Run 必须使用不同 SQLite 路径。
`host` 是绑定地址，`advertise_host` 是采集端可达地址；Docker 中访问跳板机不能使用容器 localhost。
完整字段、重放边界和异常清理见 [平台运维](../deploy/observation/README.md)。

Docker 入口分别为 `deploy/observation/deploy.sh` 和 `deploy/benchmark/deploy.sh`。
Observation 默认 minimal：一个容器里运行 Grafana、Prometheus、Tempo、Alloy，共用一个后端数据卷。`deploy.sh up full` 再启动 Loki 与 Pyroscope。官方结果仍是 SQLite / `http://127.0.0.1:8088/#/runs`；Grafana 不是结果事实来源。Benchmark 部署包含工具容器及独立只读 results 查询容器，
通过 `docker exec -it perf-benchmark bash` 进入后手动执行 CLI。

`deploy.sh up direct` 只启动 Prometheus 并直接抓取既有注册目标，保留工作台的 Run 资源查询。此档位只提供指标采集，停机期间错过的抓取不会补回。首末样本受目标注册、采集节拍和 Run 生命周期影响。命令和边界见[平台运维](../deploy/observation/README.md)。

容器配置使用 `deploy/benchmark/run.yaml`：Observer 监听动态端口，公布 `perf-benchmark:<port>`，
平台采集端从两容器共享的发现目录读取注册，通过私有 Docker 网络采集；不发布 Observer 动态端口。
SQLite 写入 Benchmark 自己的本地 Docker 数据卷，每 Run 使用独立路径，发现目录不是结果卷。
部署方式不改变 ObservationRuntime、ResultReader 或请求计时契约。
平台进程不属于 Benchmark 的 Python host/worker 进程树，资源竞争仍须纳入部署容量评估。

## Run 页面

诊断列表在网关后的路径是 `/grafana/d/perf-runs`（Grafana 自己的路径是 `/d/perf-runs`）。这不是官方结果入口；官方列表是工作台 `/#/runs`。完整操作、查询接口、分页及时间语义见 [Run 统一观测](run-observation.md)。
查询服务独立于 Observer，直接通过 ResultReader 读取 SQLite；Observer 退出或诊断数据过期不会阻断正式结果与请求下钻。

## 唯一数据路径与所有权

```mermaid
flowchart LR
    H[HTTP 原始测量事实] --> M[Metrics 有界批次和 writer线程]
    M --> S[Saver 单 writer线程]
    S --> D[权威 SQLite：事实与当前修订号]
    D -->|短事务补读| O[独立 Observer]
    S -.可丢提交唤醒.-> O
    M -.head-sampled 临时输出事件.-> O
    O --> P[Prometheus / OTLP / Tempo]
    D --> R[ResultReader：正式汇总与分页详情]
```


正式请求结果在进程内通过Metrics/Saver的有界批次和单writer线程保存；不使用结果子进程或可靠结果IPC。
主进程没有OpenTelemetry SDK Span。独立ObservationRuntime拥有socketpair datagram通道和显式Observer子进程；
只发送低频快照/提交唤醒，以及head-sampled输出诊断。普通通知最多4096字节，输出消息最多32768字节；
socket发送缓冲32768、接收缓冲65536字节，非阻塞、无新增应用队列。Observer读取已提交正式结果，通知丢失由周期补读覆盖。

CPU/RSS 由 Observer 的 psutil 在线程中采样，分别报告 benchmark、workers、benchmark_total 和 observer；共享页可能重复统计。
每批记录采样开始/结束墙钟时间，CPU 差分使用 monotonic；每组、每项指标分别记录预期与成功采样进程数量。
新进程首个 CPU 区间为未知，RSS 独立判断；枚举失败、权限错误、采样中退出或覆盖不完整时总量不可用，不公开部分和。
成功枚举为空的 workers 是有效零；standalone replay 的 benchmark/workers 为不适用。成员数量不能证明捕获了间隔内已退出的短命进程。
主进程每秒读取公开 DiagnosticSource 冻结快照。Metrics/Saver 不向 Observer 暴露可变 writer 内部状态。
Writer queued为当前等待记录，processing为正在处理的批内记录，processed为已处理记录；Saver仅在事务提交后确认。
容量包含queued和processing。指标处理与保存记录数不同，不能用一个阶段的计数推算另一阶段的未提交请求数。
`observer_revision`表示已读提交进度；queued=0不能证明所有事实已提交。

运行期间观测进程退出不取消 Benchmark。Host 记录诊断并停止发送，不自动重启。
OTLP 失败只影响诊断导出；请求事实、既有 Metrics/Saver 队列过载及 writer 失败语义不变。
`perf_benchmark_otlp_http_attempt_failures_total{reason,status_code}` 单独记录 SDK 发起的 HTTP 尝试失败：
连接超时、读取超时、TLS 错误、连接错误、其他请求错误或 HTTP 错误状态。只保存有限分类和
400–599 状态码（其他错误状态归为 `other`），不保存 URL、响应正文、异常文本或凭据。
SDK 重试后成功的中间失败仍计数；它不等同于 `trace_export_failures` 的批次失败，也不证明 Span 丢失。
同一计数和分类随 `observation_summary.observer` 收尾保存，键为
`perf_benchmark_otlp_http_attempt_failures_total:<reason>:<status_code>`，总数为 `otlp_http_attempt_failures`。
`perf_benchmark_otlp_http_attempt_diagnostics_available` 和 summary 中的
`otlp_http_attempt_diagnostics_available` 表示该细分是否启用。配置 SDK 的
`OTEL_PYTHON_EXPORTER_OTLP_HTTP_CREDENTIAL_PROVIDER` 或 traces 专用 credential provider 时，
SDK 保留原有 provider 选择、认证、TLS 和加载失败行为，HTTP 细分明确不可用；此时计数为零不能解释为已观测到零失败，
原有批次导出失败和未确认 Span 计数仍照常记录。
HTTP 超时可能发生在接收器已经收到正文之后；现有 SDK 或 Alloy 重试因此可能使后端收到相同 Span ID。
接收器计数和 Tempo 回取用于独立核对，不会把发送端失败或未确认计数改写为成功。
该记录仅在独立 Observer 的 SDK HTTP 调用中执行，保持现有 2 秒导出预算和 SDK 重试所有权，不增加应用层重试。
采集平台的 full 档为 Alloy 配置 1GiB hard / 256MiB spike（768MiB soft 拒收边界），仅该进程使用 `GOMEMLIMIT=768MiB` 的 Go 软预算；minimal 保持 256MiB / 64MiB，不注入新预算。它们是采集器资源供给，不能作为容器 RSS 硬限或压测性能门槛。详见[平台内存与数据通路验证](../deploy/observation/README.md)。
后端健康、readiness 或空 OTLP 返回 200 不证明非空批次已被接收。验收应保存独立非空诊断 Span 的 accepted/refused/exporter 计数增量，并从 Tempo 取回同一 Trace；不得绑定已有 Run 或覆盖旧丢弃、导出失败和未知原因。
Run 收尾先提交 Metrics/Saver。正常结束时，Observer 继续追赶并保留最终 endpoint 至少 10 秒，父进程总等待最多 15 秒。
主动取消时，即使已开始等待最终抓取，Observer 也会立即读取余下的已提交记录。父进程最多再给它 2 秒收尾，然后继续封存部分结果。
超时或未完成导出会记录观测不完整，已提交的请求事实可供回放。这些等待均发生在请求测量区间之外。

阶段生命周期耗时独立于 Observation/Trace 开关，记录于 SQLite 的 Run `stages` measurement；
同页客户端模块显示起止 event 与单调耗时。它只在八个 Stage 的开始/终态记录，
不在请求/流式事件热路径增加计时。具体区间和重叠含义见 [Stage Event 与阶段耗时](run-observation.md#stage-event-与阶段耗时)。

## 时间线与指标

正式实时曲线使用 10 秒桶，以桶的开始纳秒时间命名（`timeline:<start_ns>`）。
请求分布按 `request_ns` 所在桶归属；完成流量按 `response_completed_ns` 归属。
同一请求稍后才完成时，Metrics 会重新发布其请求开始桶及跨越的桶；读取方应以
`(trial, window, metric, statistic)` 替换旧点，不能只追加新时间点。
`prefill_throughput` 和 `decode_throughput` 的 `hm` 与终态窗口复用同一调和平均公式：
只对已观测的服务端 usage 样本计算，缺失样本留在 `missing_sample_count` 中，
不以零替代。非正样本沿用 `non_positive_samples` 不可用语义。
10 秒桶是运行中的局部观察；`overall`、`hold`、`steady_occupancy` 等最终窗口
由 Trial 收尾时确定，不能把实时桶值当作最终窗口结果。

`trace_mode: observe` 或 `debug` 时，每个实际执行 Turn 一个 Trace，Attempt 是独立子 Span。重试共享 Trace ID 和 Turn Parent Span ID，
使用不同 Attempt Span ID。身份包含 Run 和 Turn，跨 Trial 不会串联为一条超大 Trace。

| 事件 | 所有者与含义 |
| --- | --- |
| request.start | HTTP 客户端发起调用前；不是网卡发包时间 |
| first_output / last_output | 有效协议输出对应的原始 bytes 应用读取时间；不是每 token 事件 |
| response.complete | 协议完成、失败或取消的既有边界；不等待 `[DONE]` 后的连接 EOF |
| result.ready | Engine 得到 Executor 结果后立即记录，先于 release、Hook、Metrics 和 Saver |

Attempt Span 到 result.ready 结束。`http.response.status_code` 取该 Attempt 已持久化的最终 HTTP 响应状态码。
Turn Span 从逻辑调用开始记录，包含重试和退避等待。已 admitted 但没有真正发送的
失败 Attempt 可以拥有生命周期 Span，却没有 request.start 事件。未 admitted 对象不虚构发送事实。
Trace 使用 Metrics 计算值、unit、availability、unavailable_reason、source 和持久化的 measurement contract，
不重新算 TTFT/TPOT/E2E。TPOT 是首次到最后输出区间与 token 数关联的指标，不创建“TPOT 执行阶段”。

设置 `observation.gen_ai_provider` 后，Observer 使用已持久化的 Executor 名称识别操作。
Chat Completions 和 Responses 映射为 `chat`，Completions 映射为 `text_completion`，
Embeddings 映射为 `embeddings`。配置值表示调用方已知的提供商，比如 `openai`、`vllm` 或 `sglang`。
同一个 Run 的标准导出使用同一提供商。Rerank 和未映射的 Executor 沿用 `benchmark.turn`。

符合条件的 Turn 用原有父 Span ID 导出 GenAI `CLIENT` Span，按 `操作 请求模型` 命名，并保留 Session 链接。
末次 Attempt 必须有已记录的发起时间。调用结束取最终协议完成时间，失败时缺少协议完成时间则用 `result.ready`。
取消取 Turn 取消完成时间，以覆盖在退避期间发生的取消。
请求模型和生成参数来自实际请求画像。流式推理设置 `gen_ai.request.stream=true`，非流式请求省略该属性。
响应模型目前没有可信的持久化来源，字段留空。
Attempt 保留原有已报告用量；单次尝试的逻辑 Span 可复用该用量，重试的逻辑 Span 省略标准用量字段，
因为 Turn 记录只包含末次尝试的用量。独立回放使用 Run 记录中的提供商和 Executor。
使用 [OTel GenAI 约定](https://github.com/open-telemetry/semantic-conventions-genai/blob/e6658f14c9d9ea0760825f029cb82e7673f48fab/docs/gen-ai/client-inference.md) 的开发版本。

非流式、非文本、缺 usage、单 token 等继续保留不可观测原因。ITL 仍来自既有 Metrics 统计；
不持久化原始 chunk 或输出正文。仅 `debug` 模式下，公共 Metrics 后台处理
临时提取前 512 个输出时间戳并实时导出诊断后端；正式 ITL 仍使用完整原始样本。未采样请求
不保存该序列，错误/慢概要也不能补造它；截断后不恢复尾部 ITL 细节。`observe` 使用 `sample_rate` 确定 head sampling，并保留已有错误、重试及限速慢请求概要；`debug` 固定 100% head sampling。

`benchmark` 是默认模式：不创建请求 TraceContext、不注入 Trace Header、不构造完整 Span、不加载 Trace SDK；正式 Metrics 和 SQLite 事实照常记录。`enabled` 独立控制基础 Observation 子进程。`trace_export: false` 保留 observe/debug 的身份与 SDK Span 构建，关闭 OTLP exporter 和网络导出，用于开销校准。三个模式均不采集 Prompt/Response 正文，后台采集仍存在 CPU、内存和竞争开销。

ClockAnchor 保存单调/Unix 时钟配对及配对区间误差。请求 duration 继续使用客户端原始单调时间；
Observer 仅把已有时间换算为 OTLP Unix nanoseconds。Run 内墙钟跳变不改变已有锚点或指标。
跨主机 Trace 展示要求客户端/服务器同步时钟；不得拿双方单调时间相减，或据未同步时间线推算网络耗时。

## SQLite schema 19 与当前结果补读

旧 schema直接拒绝；measurement contract仍为standard-window-v8，诊断契约升级observation-v2。
Run保存ClockAnchor与冻结设置；Attempt保留Trace身份、采样决定及result_ready_ns等概要计时。
正式结果不保存采样输出事件，关闭 Observation 不加载可选 SDK；仍保存 ClockAnchor 与冻结设置，正式曲线、请求及 Attempt 计时不依赖诊断采集。

`ResultReader.read_updates(cursor=None, limit=500) -> ResultUpdatePage` 返回当前已提交的类型化结果。
游标为`database_id/revision/entity_kind/internal_record_id`；页面为`updates/cursor/commit_revision/caught_up/measurement_contract`。
每项包含行最近修订号、实体种类和内部键、稳定公开key、冻结record、run_id及可选trial_id。

单writer在同一事务中写结果、当前行revision和单调commit_revision；提交后非阻塞唤醒Observer。
相同内容重复提交不推进修订号，终态冲突使整个事务回滚。辅助字典和身份表不产生独立更新。
没有result_changes、永久通知历史或消费游标。分页按`(revision,entity_kind,internal_record_id)`排序，
先取身份再批量恢复该页结果；每页短事务，跨页更新通过新修订号继续补读。回滚不可见，跨库和超前游标拒绝。
`caught_up`只表示追平该页观察到的水位；修订号差是提交进度差，不能显示为未读请求数或覆盖率。

Session等可变实体只返回当前状态，不重演中间状态。Observer按身份更新可变状态；不可变终态只累计一次。
通知可合并/丢弃，仅提前唤醒；周期补读保证遗漏通知不会丢正式结果。重启从零有界重建，独立observe标记replay，
不把重建计数解释成新的请求吞吐。概要Trace可以补导；输出事件细节不能从SQLite补导。

Reader只恢复保存的结构和值，不运行公式。请求列表使用窄投影，不解码画像、计划、完整插件扩展或正文；
选中请求后读取完整详情。Console/HTML只取正式汇总、资格、分组和趋势，HTML关联数据库并给出服务说明。

### 临时输出诊断

公共Metrics Host在完整样本完成计算后，仅为head-sampled Attempt构造冻结`SampledOutputTrace`：
Run/Turn/Attempt关联、Trace身份、前512时间戳、完整事件数和截断标志。它不属于ResultRecord、不进入Saver。
通过现有Unix datagram非阻塞发送，每包最多32KiB，无新增应用请求队列；未启用Trace或无输出时不构造。

Observer导出稳定关联到Attempt的`benchmark.output_events`子Span，事件名`output.event`，
标注`output_event_not_token`、`pre_commit_diagnostic`及截断覆盖。消息可能先于正式提交，不能用它证明持久化成功。
拥塞、超大消息、Observer退出及OTLP失败只影响诊断；生产端发送/丢弃及Observer导出/失败计数可见。
Run收尾保存一次低频诊断覆盖摘要；关闭期限内未返回的Observer计数为未知，不填零。

时间线详情仅从Tempo读取，最多4个并行请求、每响应4MiB、单页总查询期限4秒。
按Trace和Attempt父子关系、Turn/Attempt身份及事件覆盖验证；区分可用、未采样、已截断、未获得或已过期、后端不可达。
缺失细节不填造ITL；非流式/非文本事件不生成正式解码阶段切片。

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

重启 observe 从 revision=0 重建内存指标，完成追赶前 ready=0；独立 observe 的 observer_replay=1，
重建 counter 增长不能解释为新请求吞吐。自动模式不持久化消费游标，
不新增 Observer 数据库、Run JSON/JSONL 副本。正常未采样请求的指标仍全量保存在 SQLite。
Trace 白名单只含 ID、固定状态、usage token 数、指标描述及数值、时间/采样诊断；
不导出正文、异常原文、headers、任意 metadata 或 URL。

## Prometheus / Grafana 语义

启用 `observation.gen_ai_token_metrics: true` 后，Observer 的 `/metrics` 按
[OTel GenAI 用量约定](https://github.com/open-telemetry/semantic-conventions-genai/blob/e6658f14c9d9ea0760825f029cb82e7673f48fab/docs/gen-ai/gen-ai-token-metrics.md)
暴露三个推理计数器，以及 Embeddings 输入 token 直方图：

- `gen_ai_client_inference_usage_input_tokens_total` 包含缓存读取在内的输入 token。
- `gen_ai_client_inference_usage_output_tokens_total` 是服务报告的输出 token。
- `gen_ai_client_inference_usage_cache_read_input_tokens_total` 是输入 token 中来自缓存的部分。
- `gen_ai_client_embeddings_operation_input_tokens` 只为有传输发起时间的 Embeddings 逻辑 Turn 记录一次。
  样本取末次 Attempt 服务报告的输入 token，重试过程不增加样本数。按 [Embeddings 约定](https://github.com/open-telemetry/semantic-conventions-genai/blob/e6658f14c9d9ea0760825f029cb82e7673f48fab/docs/gen-ai/client-embeddings.md#metric-gen_aiclientembeddingsoperationinput_tokens)，
  末次响应缺少用量时直方图记录 0，正式 SQLite 结果仍保留未知状态。直方图失败样本带低基数 `error_type`，无需模态标签。

每个已提交且实际发起的推理 Attempt 只累计一次已报告的正整数用量。重试中任何 Attempt 报告的用量都计入，缺失或零用量不增加计数。
推理计数器标签为 `gen_ai_operation_name`、`gen_ai_provider_name`、`gen_ai_request_model` 和 `gen_ai_token_modality`。
目前只有跨模态总量，模态标签取 `unknown`。采样率和 Trace 模式独立于这些计数器，独立回放不暴露这些计数器。
Alloy 抓取时添加 `benchmark_run_id`，可用它和 `observer_replay="0"` 查询指定 Run 的实时诊断序列。
计数以 Observer 读到提交记录的时间累加，正式 token 吞吐继续使用 ResultReader 的测量窗口。

- completed/ttft_seconds/tpot_seconds_per_token/e2e_seconds 按 run/trial/scope/status 分开；Attempt 与 Turn 不混算。
- unavailable 计数不填零延迟。默认面板过滤 succeeded，错误/取消另看状态计数。
- Histogram buckets 为 0.0001 × 2^k，k=0…20，额外 +Inf。运行中分位数只是“已完成样本、近似值”。
- Grafana 面板上的分位数若来自 Prometheus `histogram_quantile`，是按桶估算，可以和 SQLite 正式 P50 / P90 / P95 / P99 不一致。验收和门禁只用 SQLite / 工作台（ResultReader）的正式分位数。禁止用 Grafana 面板分位数做验收或门禁。
- metric_value/metric_available 暴露 Metrics 正式 Run/Trial/Comparison point，保留 window/statistic/unit，
  最终分位数不经过 Histogram，也不跨 Trial 求分位数平均。
- resource、observer_pending_commits/revision/updated_unixtime/ready 和 trace_dropped/export_failures 表示工具状态。
  state_age_seconds 标记主进程状态过期；未知 CPU/RSS 删除 sample，不填零。
- CPU/RSS 的 `perf_benchmark_resource_sample_unixtime` 值是本批外部采样开始时间（秒），
  `perf_benchmark_resource_available` 和 expected/observed 数量与数值从同一不可变批次导出。
  Collector 只读取快照，不执行采样；采样循环停滞而 HTTP exporter 仍在线时，采样时间不会随 scrape 刷新。
  Workbench/Grafana 仅将 available=1 且采样时间不在未来、年龄不超过 4 秒的值作为有效当前值。
- label 不含 request/turn/session/trace ID、任意 metadata 或原始错误；Trace 通过 exemplar 定位。
- 已结束 Trial 的请求 Histogram/计数在追赶完成后的最后展示周期释放；正式结果仍可从 SQLite 读取。
- Run 结束后查询的 Span 丢弃与导出失败是聚合诊断计数，不能分配给某个请求；无样本不填零。
- 本地 Prometheus、Tempo、Loki、Pyroscope 配置为7天诊断保留期。Loki 与 Pyroscope 只在 `deploy.sh up full` 的进程里执行该保留；minimal 不启动这两个后端。Run/Trial labels 限于诊断部署。进程释放 sample 不删除后端历史，正式汇总永久保留；SQLite 和 Parquet 请求明细共用 Run 结束后七天期限，安全清理见 [分层结果存储](tiered-result-storage-design-2026-09-30.md)。后端配置和部署生效方式见[平台运维](../deploy/observation/README.md#日志存储与排错)。
- Prometheus 收到一批结果的时间晚于请求完成，rate(completed_total) 不是精确请求完成时间轴的吞吐。

Workbench 资源预览使用所选范围末五分钟，最多 60 个查询格点；最后格点恰好位于所选结束时刻。
每个资源组的一次 PromQL 同时返回数值与来源时间投影，按完整标签和格点配对后才截短显示标签。
CPU/RSS 使用 `collector_sample`；服务、DCGM 和 Ascend NPU Exporter 使用 `prometheus_sample`，后者只证明 Prometheus 保存样本的时间，不能证明硬件或 exporter 内部缓存刚更新。
`DCGM_FI_DEV_FB_USED` 保留 exporter 原始 MiB 数值（1 MiB = 2²⁰ bytes），GPU 显存面板使用 Grafana 的 `mbytes`（IEC）显示，查询不增加数值换算。
`decmbytes` 表示十进制 MB，不能用于该原值；例如 15065 MiB 约为 14.712 GiB，不是 15065 MB 或 bytes。
单位依据见 [NVIDIA exporter 字段定义](https://github.com/NVIDIA/dcgm-exporter/blob/main/etc/dcp-metrics-included.csv) 与 [Grafana 11.6.11 单位定义](https://github.com/grafana/grafana/blob/v11.6.11/packages/grafana-data/src/valueFormats/categories.ts#L161-L162)。
服务及其余预览时效为 30 秒，GPU 为 15 秒。历史各点相对于自身求值时间判断，摘要相对于所选结束时刻判断。
曲线保留完整横轴、缺测间断和孤立有效点；零有效，最新不可用时主值为空，旧值单独标记“上次观测”。
查询失败不会把缓存标成当前可用；序列上限仍为工具 10、服务 6、GPU 4，并显示是否截断。
Results 服务复用有界 HTTP 连接池（总计 12、单来源 12），操作总超时 4 秒；Observer GPU loop 单连接、总超时 3 秒，单轮结束后再等待五秒。
取消会等待所有本轮任务退出，所有者关闭时释放连接，不自动重试或缓存错误。协议与时效细节见[改进方案](observation-improvement-plan-2026-10-19.md)。

[Prometheus Histogram](https://prometheus.io/docs/practices/histograms/)、
[命名与 Label](https://prometheus.io/docs/practices/naming/)

## Ascend NPU Exporter

在启用 Observation 并设置 `discovery_dir` 的 Run 中，将已部署的 NPU Exporter 加入现有 `observation.targets.gpu`。例如：

```yaml
gpu:
  - address: ascend-node:8082
    service_name: npu-exporter
```

以上片段位于 `observation.targets` 下。默认抓取路径为 `/metrics`，可与 DCGM 目标并列配置。工作台的「GPU / NPU」详情页可按来源实例和 NPU 编号选卡，在四条预览序列上限内查看该卡的三条曲线。Grafana 的「Ascend NPU」行使用本 Run 的设备样本，支持 `npu_instance` 和 `npu_id` 多选。direct 档位也可通过 `shared_gpu` 在工作台观察常驻 NPU 目标，范围限于 Run 与查询时窗的交集。

| 展示项 | 原始 Prometheus Gauge | 原始单位与含义 |
| --- | --- | --- |
| AI Core 利用率 | `npu_chip_info_utilization` | %，保留 0–100 数值 |
| HBM 已用容量 | `npu_chip_info_hbm_used_memory` | MB，保留 Exporter 原值，Grafana 使用 `decmbytes` |
| NPU 功耗 | `npu_chip_info_power` | W；Atlas 推理系列产品上报板卡功耗，其他产品上报处理器功耗 |

三项均使用 Exporter 标签 `id`（NPU ID）与 Prometheus 抓取标签 `instance` 定位设备。`vdie_id` 是可选的设备唯一标识，`model_name` 为处理器名称，`pcie_bus_info` 为 PCIe 信息。容器、Pod 和命名空间标签保留在原始序列中。工作台与 TUI 遇到同卡同指标的重复序列或相互冲突的设备 UUID 时显示不可用。HBM 指标取决于产品支持，缺失时保留缺测。指标、设备标签、功耗范围及产品支持列表见[昇腾 MindCluster Prometheus 指标 API](https://www.hiascend.com/document/detail/en/mindcluster/2600/clustersched/schedulingug/docs/en/scheduling/api/npu_exporter/01_prometheus_metrics_api.md)。

## 推理引擎接入与验证界限

查看 vLLM / vLLM-Ascend 的 CPU KV 卸载用量时，在 Run 的 Grafana 看板展开「2.2 · KV 卸载」。原生 CPU 池、LMCache 本地内存与共享存储的指标口径见 [KV 卸载](grafana-metric-access.md#kv-卸载)。

DCGM 基础 GPU 遥测的 Docker/nerdctl 部署见 [GPU 部署](../deploy/gpu/README.md)。这是实时远程 GPU 观测路径。
CUDA kernel 诊断不经过工作台或 Grafana：由环境所有者使用 `nsys` 独立采集，并在 Nsight Systems 中查看原始时间线。平台不提供 Nsight 采集脚本、Loki 摘要导入或 Nsight 面板。`up full` 里的 Loki 仍只接收日志。

当前本地只有 Ollama。vLLM/SGLang 预留 `http://<ip>:<port>/metrics`，默认 targets/engines.json 为 []。
Alloy 使用原生 Prometheus scrape，不从这些指标反推服务端 Span，不改 vLLM/SGLang Scheduler/Batch/GPU 埋点。
引擎 scrape 显式采用 `metric_name_validation_scheme = "utf8"` 和
`metric_name_escaping_scheme = "allow-utf-8"`，使名称协商保留服务原生的 `sglang:`、`vllm:`
前缀；查询直接使用原名，不增加改名或兼容查询。真实 SGLang 0.5.20 对照中，默认协商得到
`sglang_` 名称，显式配置后原生冒号指标在 Prometheus 中可读。接口返回 200 或 scrape 的
`up=1` 只能证明采集成功，仍需逐项核实目标指标名称、来源时间与可用性。
SGLang 需按版本启用 --enable-metrics；具体配置见[平台说明](../examples/observation/README.md)。
客户端已有 Trace Context 传播契约保留，服务端 Span 接入与 detailed tracing 验证留到后续。

未来验证父子关系时，先以 sample_rate=1 做少量功能请求：Alloy 同时接收客户端和服务端 Span，
Tempo 中关联服务 Span 的 Trace ID 必须一致，client Attempt Span ID 应为其直接或间接祖先。
随后恢复 1% 并独立对照 vLLM tracing 开/关。没有服务端 Span 时不能声称全服务链路已验证，
即使客户端已完整覆盖 request.start 到 result.ready。

SpanKind 表示操作角色，不表示部署位置：远端推理服务也可以产生 INTERNAL Span。
Workbench 的 `server-evidence` 只接受相同 Trace、且祖先链连接到所选已提交 Turn 的客户端 Attempt 的外部服务 Span，
按 Span ID 去重。`server_spans` 仅计 SERVER；`service_internal_spans` 计关联外部服务的 INTERNAL，
`service_other_spans` 计其余类型，`linked_service_spans_by_kind` 保留实际类型计数，`services` 列出实际服务身份。
缺少或为空的服务身份只计入 `unattributed_linked_spans` 并保留未知，不据此判定为外部服务；响应类型无效则明确标记响应无效。
只取得 INTERNAL 时明确显示“已取得关联服务内部 Span，未取得 SERVER Span”，不会将 INTERNAL 改称 SERVER。
这些是 Tempo 诊断证据，不填补正式服务端计时或 TTFT，不改变 SQLite 的指标事实；未取回的历史 Span 仍保持缺失。

## 工作台 CLI 诊断日志

页面启动的 CLI 使用独立的结构化诊断日志，即使在 Saver 建立 Run 之前失败，也能查询退出码和安全的异常类型、仓内文件及行号。不保存任意 stdout、日志消息、异常正文、源代码行、数据集正文或凭据；Windows CRLF 与 POSIX LF 使用相同的安全投影。

每个日志最多 1 MiB，目录最多 64 MiB、512 个文件，活动日志预留完整容量。预算耗尽时拒绝启动新任务，不删除未知历史。任务查询 API 只返回最后 4096 字节，并分别报告日志与尾部预览是否截断。

诊断收集每秒检查 CLI 是否已经退出；退出后最多再排空一秒。若后代仍持有输出管道，关闭本工作台持有的读取端，记录 `state=failed`、`error=DiagnosticDrainTimeout`，保留已取得的日志。不向后代发送终止信号，不改变 CLI 退出码或改写 SQLite 请求事实。诊断磁盘错误也明确报告，不阻塞输出管道清理。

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
