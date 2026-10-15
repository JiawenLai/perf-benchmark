# Trace：参考 Latitude 的互通与生命周期，保持压测测量边界

日期：2026-10-14。本文区分上游源码事实、本仓设计和仍需真实服务验收的部分。

## 结论与来源

Trace 继续建立在已有的正式结果链路 `MeasurementFact -> Metrics -> Saver -> SQLite -> ResultReader` 之上。主进程只保留确定性的身份、采样、传播和必要的有界诊断交接；Observer 子进程根据已提交事实构建 Span，再批量导出。OpenTelemetry SDK、脱敏处理、网络导出与视图构建均位于 Observer。Trace 丢弃、Collector 断连和 Observer 退出不改写请求事实或指标。[本仓 Observation 契约](observation.md)

Latitude 当前默认分支为 `development`；本次研究固定到提交 `c4dcea6176263d4f6fee9eee70c05b31d1bf67cc`，避免把可变分支当作可复核证据。它适合借鉴的能力是标准 OTLP、明确的 SDK 生命周期、Agent/LLM 的关联结构、导出侧属性处理以及独立 ingestion/worker。[Latitude Python SDK](https://github.com/latitude-dev/latitude-llm/blob/c4dcea6176263d4f6fee9eee70c05b31d1bf67cc/docs/telemetry/python.md)、[OTLP 文档](https://github.com/latitude-dev/latitude-llm/blob/c4dcea6176263d4f6fee9eee70c05b31d1bf67cc/docs/telemetry/otel-exporter.md)

本仓已有可选 `opentelemetry-sdk` 和 HTTP OTLP exporter，`uv.lock` 锁定版本为 `1.44.0`；本次不增加 Latitude SDK 或 TypeSafe 运行期依赖。[依赖](../pyproject.toml)、[锁文件](../uv.lock)

## 上游具体做法与取舍

| 上游证据 | 本仓采用方式 | 不采用的部分及原因 |
| --- | --- | --- |
| Latitude `LatitudeSpanProcessor` 默认选 `BatchSpanProcessor`；`disable_batch` 才改用 `SimpleSpanProcessor` | 保留 Observer 的批量、单出口和有界队列；复用现有 OTLP exporter | 不把 SDK Span 创建或同步 exporter 放到请求执行链 |
| Latitude `on_start` 序列化 tags/metadata，`on_end` 执行 cost tracker 后再进入批处理 | 仅从冻结、已提交结果派生诊断属性 | 异步导出仍有同步 CPU 成本，不能据此声称压测开销为零 |
| Latitude `ExportViewExporter` 在导出时复制脱敏后的 attributes/events，不修改共享 ended Span | 属性处理保持在 Observer；默认不采集 Prompt/Response 正文 | 不给正式事实增加内容副本，也不以脱敏作为默认收集正文的理由 |
| Latitude ingestion 使用标准 OTLP HTTP，交给存储与队列；worker 执行后续处理 | 采用标准 OTLP Collector/Tempo 互通和明确的 flush/shutdown | 不引入其完整 SaaS 存储、计费、评估、任务队列架构，已有 SQLite 与 Collector 足够 |

上表源码：[Span processor](https://github.com/latitude-dev/latitude-llm/blob/c4dcea6176263d4f6fee9eee70c05b31d1bf67cc/packages/telemetry/python/src/latitude_telemetry/telemetry/latitude_span_processor.py)、[export view](https://github.com/latitude-dev/latitude-llm/blob/c4dcea6176263d4f6fee9eee70c05b31d1bf67cc/packages/telemetry/python/src/latitude_telemetry/telemetry/export_view.py)、[ingestion 路由](https://github.com/latitude-dev/latitude-llm/blob/c4dcea6176263d4f6fee9eee70c05b31d1bf67cc/apps/ingest/src/routes/traces.ts)、[worker](https://github.com/latitude-dev/latitude-llm/blob/c4dcea6176263d4f6fee9eee70c05b31d1bf67cc/apps/workers/src/workers/span-ingestion.ts)。

OpenTelemetry 的 batching 规范明确允许队列满时丢弃 Span，并规定批量出口的调用串行化。Python `1.44.0` 的实现使用有最大长度的 deque 与后台线程；满队列时记录丢弃并淘汰旧项。因此它是诊断交接机制，不能替代 Metrics/Saver 的可靠事实队列，也不保证后台线程不会争抢 CPU。[OTel batching 规范](https://opentelemetry.io/docs/specs/otel/trace/sdk/#batching-processor)、[Python 1.44.0 实现](https://github.com/open-telemetry/opentelemetry-python/blob/v1.44.0/opentelemetry-sdk/src/opentelemetry/sdk/_shared_internal/__init__.py)

## 本仓模式与最小闭环

`trace_mode` 以 `benchmark / observe / debug` 明确表达用途，替换 `trace_enabled`，不保留旧字段、别名或兼容分支。`enabled` 继续控制基础 Observer；`trace_export` 只控制导出，用于区分构建开销和网络开销。

| 模式 | 请求执行期间 | Observer / 重放 | 边界 |
| --- | --- | --- | --- |
| `benchmark`（默认） | 不建请求 TraceContext，不传播 Trace Header，不采集输出事件 | 已有 ClockAnchor 与正式结果足以在结束后重建概要 | 保留完整性能计量；离线 Trace 不代表服务端埋点 |
| `observe` | 稳定 head sampling，默认 `sample_rate=0.01`；采样决定重试一致 | 从正式结果补导错误、重试、慢请求概要；全部受总容量限制 | tail 概要不意味着服务端已采样，也不恢复未记录内部过程 |
| `debug` | 全量 head sampling；输出事件仍限定最多 512 个 | 构建完整已记录层级，报告截断与丢弃 | 全采样不等于无损；仍不采集 Prompt/Response 正文，不生成逐 token 日志 |

具体采样与队列细节由 [Observation 文档](observation.md) 定义。独立采样的 Observe 请求可能指向未导出的 Session Span；应保留身份和 link，不伪造缺失 Span。Debug 则让全部已记录 Session/请求层级可见。Session lifecycle Span 使用自己的 Trace，并通过 links 关联确定性请求身份，避免为了构树长期保留 Session 状态缓存。

离线重建使用确定性身份，标注 `offline_reconstructed` 与 `propagated=false`。离线采样基于已保存身份；它不能声称与在线 head selection 一致。重建只能恢复实际保存的 Session、Attempt、请求测量边界和已计算指标，不能补出网关、GPU、Prefill/Decode、工具调用或 Agent 思考过程。跨主机时间未校准时也不能根据 Span 间距计算网络耗时。

错误和慢请求优先级不能绕过共享的数量/字节上限，in-flight 也计入容量。主动未采样、速率限制、队列满、序列化/导出失败、输出事件截断应分开计数，避免把期望的采样率解释成数据丢失。关闭导出时仍消费和构建旁路数据，才能量化采集成本；关闭 Trace 时保持 SDK 的惰性导入。

## TypeSafe：智能判断应放在哪些位置

TypeSafe 官方建议让代码控制流程与确定性计算，让 System One 提供窄、类型化的判断。`Choice` 在有限候选中选择，`Noul` 返回命题成立的概率；类型正确不保证事实正确，置信度阈值必须在本项目数据上验证。[编程方法](https://docs.typesafe.ai/concepts/how-to-build-with-system-one.md)、[Choice](https://docs.typesafe.ai/primitives/choice.md)、[Noul](https://docs.typesafe.ai/primitives/noul.md)、[置信度](https://docs.typesafe.ai/confidence.md)

本次探索得到以下适合后续独立离线能力的机会，不把 AI 接入请求执行或正式指标计算：

| 机会 | 代码提供的事实/候选 | 智能判断及输出 | 约束 |
| --- | --- | --- | --- |
| 异常诊断分类 | 已提交错误状态、服务错误片段、CPU/lag/队列/导出计数 | `Choice` 选择负载生成不足、服务端限流、Observer 拥塞、证据不足等已定义类别 | 判定是诊断假设，附来源；不改 Turn 状态、retry 或 Run 验收 |
| 服务日志与 Trace 证据定位 | 代码先提取时间区间、request ID、候选日志行/Span | `Choice` 选择相关证据，含 `none`，复制原始候选身份 | 不用模型生成 ID、补时间戳或猜 token 数 |
| 性能报告归因检查 | 报告的一条结论及其对应实测数据/Trace 引用 | `Noul` 或 `Choice` 检查证据是否足够；不足时显示不确定 | 不能把“可能”为服务变慢的证据，也不自动放宽性能门槛 |

这些模式参考 [候选值选择](https://docs.typesafe.ai/cookbooks/pre_parsed_value_extraction_cookbook.md) 与 [引用核查](https://docs.typesafe.ai/cookbooks/citation_check.md)。先用真实标注案例验证误判率、证据覆盖、延迟和成本，再决定是否增加独立集成。JSON/SSE framing、HTTP Header 校验、usage 解析、计时公式、采样、结果 schema 校验和可靠写入继续使用确定性代码；这些机制已有明确协议，使用语义模型会增加不可复现性。

## Observer Overhead Benchmark

本仓增加独立脚本 [observer_overhead.py](../benchmarks/observer_overhead.py)，同一 open-loop 工作负载至少做五轮配对。三组分别为：

1. `off`：使用 Benchmark 模式关闭 Trace，基础 Observer、正式 Metrics/Saver 照常运行，避免把基础采集与 Trace 成本混在一起。
2. `construct`：Trace 开启并构建 Span，`trace_export=false`。
3. `export`：同样采样与构建设置，开启完整 OTLP 导出。

在轻载与接近客户端容量的高负载各跑三组，保持请求内容、输入/输出目标、测量公式、到达计划、并发限制、硬件与服务端配置一致。记录原始各轮结果，交替/轮换执行顺序，避免只取最好轮次。OTel 官方性能规范也把 instrumentation CPU、内存和 export 成本作为不同维度测试。[官方性能基准规范](https://opentelemetry.io/docs/specs/otel/performance-benchmark/)

| 核验项 | 必须记录的口径 | 初始工程目标 |
| --- | --- | --- |
| 负载是否按期产生 | offered、admitted、实际开始发送 RPS、完成请求数、执行/排队/收尾窗口 | 实际发送速率相对配对基线变化不超过 1% |
| 吞吐与尾延迟 | 同一窗口吞吐；TTFT/TPOT/E2E P99，保留 availability | 吞吐下降不超过 1%；尾延迟增加不超过 2% |
| 客户端资源 | 相同测量时长内 benchmark 与 Observer 分开/合计 CPU-seconds、RSS、loop lag；CPU%=100 表示一核 | CPU-seconds 相对配对基线增加不超过 5%，不解释为 CPU 使用率增加 5 个百分点；既有 lag 门槛照常执行 |
| 观测覆盖与故障 | sampled、tail-selected、截断、queue/rate/export drops、失败与 incomplete | 可解释且可见；不以丢弃正式请求事实换取性能 |

阈值是工程验收目标，不是 Latitude 或 OTel 的保证。接近零的 CPU/latency 分母、缺失 TPOT、未到达稳态、有效样本不足、轮间噪声大于阈值时，应报告不可判定并保留原值。不能把 unavailable 填成 0 后判通过。`construct - off` 反映身份/交接/构建等整体采集成本；`export - construct` 反映该负载下出口的增量成本，两者均可能包含共享资源竞争。CPU 门槛针对主压测进程；Observer 的独立资源采集保存在各轮 Prometheus 诊断快照中，不把它混入主进程 CPU-seconds。

```bash
uv run --extra observation python -m benchmarks.observer_overhead \
  --request-rates 20 500 --concurrency 64 --chunks 8 --output-rate 200 \
  --trace-mode observe --sample-rate 0.01 --rounds 5 \
  --output benchmarks/reports/trace-overhead.json
```

`--request-rates` 是 open-loop 目标请求/秒；`--output-rate` 是 fixture 每个请求的输出事件/秒，两者不能互换。实际发送 RPS 从 transport 的 `started_ns` 统计，完成吞吐按完成时刻统计。TPOT 从首末输出时间与服务 usage 的 completion_tokens 计算。请求正文与 Go fixture 哈希必须一致；丢失、子进程失败、测量缺失和未达到目标 RPS 都会阻止通过。默认高负载点未宣称是这台机器的容量上限，需先独立校准，再设置相应请求速率。原始报告放在已忽略的本地 reports 目录中。

脚本默认的本地确定性 streaming fixture 只验证闭环、数据口径、结果保持和客户端开销，不能代替真实 vLLM/SGLang 的性能验收。真实验收还需要少量 `debug` 请求核对客户端与服务端 Trace ID、parent/link、采样标志；再恢复 Observe 低采样重复同负载对照。服务端详细 tracing 的 on/off 必须独立控制，不能与客户端 Observer 开关同时切换后归因。

## 2026-10-14 本机实测：开销验收不可判定

后续排查发现该次脚本直接构造了 `reuse_session_arrival=False` 的策略，绕过了 single-turn-open-loop Plugin 的策略工厂。因此下列初次实验只保留为诊断证据，不能作为生产调度策略的 Trace 验收。修复、原门槛复测与当前结论见 [负载生成器排查及复测](trace-overhead-investigation-2026-10-14.md)。

完成轻载 20 RPS、高载 1000 RPS，每个负载五轮配对、每轮 `off / construct / export`，共 30 次运行。每次预热 1 秒、测量 5 秒，最大并发与 pending 上限均为 64；每请求正文 4096 bytes，fixture 返回 8 个输出事件、usage completion_tokens=8，每请求输出事件速率 200/s。使用 Observe、10% head sampling，以增加短实验中实际请求 Span 的样本量；这不是默认 1% 采样的正式验收。

原始报告保存在本地、Git 忽略的 [trace-overhead-observe-10pct-final-2026-10-14.json](../benchmarks/reports/trace-overhead-observe-10pct-final-2026-10-14.json)。各轮保留请求速率、延迟、主进程 CPU、诊断资源快照、formal validity、丢失与失败计数及源码/fixture/body 哈希；harness 的临时 SQLite 在收尾后删除，这份报告不保留原始数据库。

| 目标负载 | 实际开始 RPS 范围 | 正式负载资格通过 | Trace 丢失/导出失败 | 结论 |
| --- | --- | --- | --- | --- |
| 20 RPS | 20.0–20.0 | 14/15 | 0/0 | 一轮最大 Scheduler lag 超限；部分配对置信区间跨过门槛 |
| 1000 RPS | 132.4–1004.0 | 3/15 | 0/0 | 多轮最大 Scheduler lag 超限、一次明显发压不足、一次 pending Session 队列过载 |

所有 Trace On 运行均实际处理了 Attempt Span：轻载每轮 15 个，高载完整运行通常为 603 个；过载运行也保留已处理的 176 个请求 Span。只处理 Session Span 不再能满足实验守卫。第一次尝试使用旧 fixture 的临时身份模式，所有 Session ordinal=0，使请求采样决定相同；该尝试已中止，不参与任何验收。现在所有 fixture Session 都使用唯一 ordinal，校准脚本显式使用与 PreparedCorpus 类似的 `prepared` 身份模式。

以下为五对样本的中位数百分比变化，**包含不合格轮次，仅展示诊断数值，不作为有效的性能增减结论**：

| 负载 | 对照 | 实际开始 RPS | TTFT P99 | TPOT P99 | E2E P99 | 主进程 CPU-seconds | 验收 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 20 | off → construct | 0.000% | -0.470% | -0.004% | -0.254% | +0.828% | inconclusive |
| 20 | construct → export | 0.000% | +1.685% | +0.028% | +0.571% | -15.667% | inconclusive |
| 20 | off → export | 0.000% | -2.509% | +0.106% | +0.316% | -22.978% | inconclusive |
| 1000 | off → construct | +0.020% | -0.162% | -0.038% | -0.042% | +12.440% | inconclusive |
| 1000 | construct → export | -0.378% | -0.066% | +0.023% | +0.035% | -14.985% | inconclusive |
| 1000 | off → export | -0.080% | +0.656% | -0.037% | -0.179% | -3.208% | inconclusive |

高载第 2 轮 `export` 明确失败为 `SchedulerOverloaded: Session pending queue exceeded max_pending_sessions=64`，不是被当成成功样本遗漏；Metrics/Saver writer 没有报错，Observer 完整收尾，已确认的 Trace 没有丢失。基线 `off` 同样有负载资格失败与明显发压不足，不能据此把失败归因为 Trace。短窗口尾延迟与 CPU 波动较大，bootstrap 区间及每轮原值均保留在报告中。门槛、队列上限、测量公式与不合格轮次均未放宽或删除。

正式性能结果继续使用 Benchmark 模式。Observe/Debug 功能与事实保持已验证，但当前本机实验不能证明它们满足 1% 吞吐、2% P99、5% CPU 的验收目标。后续应在受控资源与稳定的客户端容量点延长测量窗口，再以真实 vLLM/SGLang 同一负载重复；服务端 tracing、GPU 和 Collector 资源竞争仍需分别验证。

## 最终功能验证

| 验证 | 结果 |
| --- | --- |
| `uv lock --check` | 通过，未新增依赖 |
| `uv run pytest -q` | 1724 passed、47 skipped；无 warning |
| Executor/Runtime/Pipeline/E2E 的 statement + branch 覆盖率 | 当前执行链综合 90.23%，699 passed、5 skipped；保留原 90% 门槛和所有生产文件 |
| 显式开启真实 Ollama 流式/非流式 E2E | 2 passed |
| 前端 typecheck / 全部前端单测 | 通过 / 19 passed |
| 改动范围 Ruff / `git diff --check` | 通过 |
| 核心物理行数 | 10,183，低于原 10,200 硬门槛；分类规则、排版和门槛未放宽 |

功能测试覆盖三种模式、Debug 对普通采样率的覆盖、离线 ID 重建与未传播标记、无时钟时不可重建、Session 生命周期与跨 Trace links、输出事件 512 上限、无导出模式的请求 Span 计数、过载/失败/取消/关闭超时的诊断丢失统计，以及主进程不加载 Trace SDK。子进程监视保留单个退出等待任务；真实子进程测试确认不会每秒积累被取消的 `Process.wait()` futures。

真实 vLLM/SGLang 执行与 Alloy/GPU 整栈检查因未提供对应部署前置条件而未执行。Ollama 的真实执行验证与本地 Go fixture 开销实验分别报告，不代替这些检查。TypeSafe 在本轮用于评估离线诊断的智能判断机会，未添加 SDK、AI 请求或依赖；协议解析、计时、指标、采样和正式结果判定全部保持确定性。

本次 Trace 改动单独提交，原有 AGENTS.md 修改不纳入提交。生成日志、原始实验报告和覆盖率数据保留本地、未加入 Git。

原始数据库、日志、缓存、逐轮 JSON 与下载资源保留在本地 artifact 目录，不加入 Git；仓库只保留脚本、来源与紧凑结果摘要。当前是否达到门槛，以本次运行产生的实测摘要为准。
