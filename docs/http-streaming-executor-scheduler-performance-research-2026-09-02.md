# 当前决策：修复异常收尾，暂缓性能优化与 Go 迁移

> 本文是当时版本的测量/研究记录。当前 Plugin、Attempt 和 Hook 接口以 [架构说明](architecture.md) 与行为测试为准。

本节优先于下文历史研究中的迁移建议。生产 Executor 继续使用 Python；Go 代码仅保留为基准对照，不注册为生产 Stage Plugin。历史实测数据、容量限制和优化／迁移方案全部保留，后续有明确性能需求时再启动，不能将本轮收尾修复等同于性能验收通过。

## 本轮异常收尾修复

- `PreparedBody` 显式、幂等释放 mmap view；runtime 登记准备结果，释放未发送、发送失败及已完成的正文。构造错误也释放已取得的临时 view，不依赖 GC 或异常 traceback 被回收。
- runtime 持有后台准备任务，关闭前等待线程完成；live history 在提交准备工作前复制轻量映射，避免 Session 清理与后台读取竞争。
- 既有资源所有者通过一次性关闭任务排空资源，等待者重复取消不能打断关闭；scheduler 等待 worker 收尾，不覆盖首个错误。后续关闭失败保留为附加诊断。
- Go 基准由独立回包循环登记每个请求的实际终态与统计；取消意图不改写已完成的成功回包。EOF、异常退出及 IPC 故障结清 pending 并显式报告错误。
- Metrics／Saver 过载仍使运行失败，保留已提交 SQLite 结果，不扩大队列，不修改协议契约、配置或数据库 schema。

## 验证范围与后续方案

回归覆盖强引用／traceback 存活、构造失败、线程准备取消、重复取消、多个关闭失败、Go 正常／异常退出，以及 Python／Go 下的 Metrics 和 Saver 小并发过载。过载通过基准专用 `--fault metrics-overload`、`--fault saver-overload` 在已有结果提交后触发真实队列拒绝，不接纳伪造记录；不使用机器相关吞吐断言。

实施后运行 `uv lock --check`、普通测试及上述小规模故障回放；本轮不重跑完整吞吐矩阵，也不要求真实模型 E2E。下文旧版本异常收尾失败记录保留用于追溯，不代表修复后的回归结果；历史正常路径 Go 成绩也不构成生产迁移批准。

后续只有收到性能优化要求时，才按保留方案重新建立同机基线、定位实际瓶颈、比较最小 Python 修改与包含 IPC／生命周期成本的 Go 完整路径，再决定是否迁移。

---

# HTTP 流式 executor/scheduler 性能调研

日期：2026-09-02

## 结论

当前将保留 Python 作为待验证假设，而不是已经证实的最优结论。验收基线是
1000 并发、每路 20 个非空输出 SSE event/s；是否优化或引入 Go，由完整链路实测决定。

修正：`orjson.loads` 持有 GIL，后台解码不等于与收包完全并行；`iter_any()` 时间戳
是应用读取时刻，不是内核到达时刻；`memoryview` 避免应用层正文拼接，不代表
HTTP/TLS/socket 全链路零拷贝。[orjson 官方说明](https://github.com/ijl/orjson#deserialize)

| 关注点 | 当前实现 | 决策 |
| --- | --- | --- |
| 请求正文 | admission 前准备；以 `memoryview` 分段直接写入 aiohttp writer。 | 保留，不在 worker 中重新 JSON 序列化或复制大正文。 |
| 连接 | 每个 executor runtime 一个 `aiohttp.ClientSession`；connector 不做 admission 限制。 | 保留，不要每请求新建 session。 |
| 接收计时 | `response.content.iter_any()` 返回字节后立即记录时间。 | 保留，必须早于 SSE/JSON、Hook、metrics、SQLite。 |
| SSE 解码 | bytes framing 和 `orjson.loads` 在有界 decoder worker 执行。 | 保留；过载必须失败，不能形成隐式 backlog。 |
| 调度 | 固定 `C` 个 worker 消费 `maxsize=C` 的 Session 队列。 | 保留，不为每个请求创建无界 task。 |
| Go | sidecar 会增加 IPC、时钟域和结果协议问题。 | 当前拒绝；仅在量化门槛失败后评估。 |

这不是“Python 在所有条件下都更快”的断言。本次是源码调研，没有运行客户端性能
实验；任何目标并发和 chunk rate 都必须通过本文定义的测量门槛后才可被宣称支持。

## 测量路径与时间边界

```text
准备好的请求体（admission 前）
  -> aiohttp POST / socket write
  -> response.content.iter_any()
  -> 立即记录 received_ns
  -> 有界 decoder queue
  -> SSE framing + orjson + output sample
  -> 请求完成后的 Metrics/Saver
```

`received_ns` 是 aiohttp 向进程交付原始字节缓冲区的时刻。当前事件之后的解析不会
直接加入该时间戳，但之前的 GIL 竞争或 event-loop 阻塞仍可能推迟读取。若一个 transport buffer 含多个 SSE
event，它们会共享同一个时间戳；传输层已合并后，客户端无法恢复各 event 独立的
线上到达时刻。

`request_started_ns` 目前在调用 `ClientSession.post` 前立即记录。它是客户端观察到
的请求开始，包含 connector 获取和必要时的建连；不是内核层“首字节已写出”的时间。

## 当前实现评估

### 发送

`OpenAIChatRuntime.prepare_turn` 在进入 scheduler ready window 前完成 Hook
interception、live history 组装和 JSON 构造。`execute_turn` 只发送已准备请求并消费
响应，避免 payload 读取、Hook 和 JSON 编码污染 admitted 请求。

`_snapshot_body` 和 `_request_body` 仅生成小 JSON prefix/suffix；大的 messages 保持
mmap-backed `memoryview`。`_PreparedJsonPayload.write` 分段写入并在发送后释放 view。
transport 的单个 session 加 `TCPConnector(limit=0)` 保证调度权仍属于 scheduler，
而不是被 aiohttp connector queue 隐式接管。

源码：`perf_benchmark/plugins/executor/openai_chat/runtime.py:68-139`、
`perf_benchmark/plugins/executor/openai_chat/runtime.py:310-365`、
`perf_benchmark/runtime/http.py:81-141`。

### 接收、解析和过载

`HttpResponse.chunks` 使用 `iter_any()`，并在每个 buffer 返回后立刻用
`perf_counter_ns()` 创建 `ReceivedChunk`。`consume` 把不可变 bytes 交给 decoder，
不在 event-loop 线程解析。

2026-09-03 修复低并发 split-framing 误过载：decoder 全局容量固定为 8,192 个尚未处理完的
`ReceivedChunk`（包含排队和正在解析的片段），不再使用 `2 * concurrency`。一次响应可以瞬间
产生多个网络片段，片段数不能由请求并发数推导。所有分片共享同一容量；open/finish/stop
另有控制消息余量。容量按记录而非字节计数，正文内存仍取决于网络块大小。
接收路径不等待、不合并片段、不修改原始接收时间戳。slot 或 shard queue 耗尽仍会抛出
`StreamDecoderOverloaded`、取消 Run 并保留已经提交的结果。这是正确的压测语义：
如果客户端无法实时消费流，结果无效，不能静默积压后继续报告低时延。

2026-09-03 职责拆分后，decoder 在同一后台线程中调用底座 `SSEDecoder` 完成标准 SSE 解帧，
再由 OpenAI 插件使用 `orjson.loads` 解释完整事件。sample 关联终止空行到达的接收时间，
`first_output_ns` 和 `last_output_ns` 在解码后回填，Hook 在测量区间结束后才发送。
完整 `[DONE]` 是流式成功的必要条件；EOF 不再作为缺失 DONE 的成功替代。
这次协议正确性调整不代表下文历史性能门槛已经通过。

源码：`perf_benchmark/runtime/http.py`、`perf_benchmark/runtime/sse.py`、
`perf_benchmark/plugins/executor/openai_chat/response.py`。

### Scheduler 与 ready window

closed-loop scheduler 只有一个 producer、`maxsize=C` 的队列和固定 `C` 个长生命周期
worker。worker 仅调用 `SessionRunner.run`，不直接接触 HTTP、metrics 或 saver。错误时
取消 producer 和 workers 并等待退出。prepared Session stream 至多 prime `C` 个
Session，随后逐个交付；没有无界 request task 集合或正文预取队列。

源码：`perf_benchmark/plugins/scheduler/_closed_loop.py:14-80`、
`perf_benchmark/pipeline/preparation/streaming.py:216-276`。

## 四个参考实现的对比

| 工具 | 请求流实现 | 可借鉴之处 | 不应照搬的部分 |
| --- | --- | --- | --- |
| vLLM benchmark | `aiohttp` + `response.content`；接收协程内逐 chunk UTF-8 decode 和 `json.loads`。 | 指标术语、最小 raw streaming baseline。 | 每请求创建 session，协程内解析/拼接输出，适合作为参考而非可扩展热路径。 |
| GuideLLM | `httpx.AsyncClient.stream` + `aiter_lines()`，随后 handler 标准 `json.loads`；可用 worker process group。 | `[DONE]`/终态及时 break，协议覆盖丰富。 | bytes 转文本和 handler 工作都在接收协程；分布式调度职责宽于本项目 Stage Plugin 边界。 |
| EvalScope | 复用 aiohttp session、`iter_any()`，随后 inline framing/decode/JSON；closed/open loop 使用 semaphore 与动态 task。 | absolute-monotonic open-loop pacing 和有界 in-flight 集合。 | 接收协程承担解析与响应处理，更重功能覆盖而非请求路径隔离。 |
| AISBench | 自定义 `iter_lines` 做拼接/replace/split，随后 UTF-8 decode、标准 `json.loads`；retry 位于 model path。 | 协议/template 覆盖可转化为 executor plugin。 | 整块 buffer 复制及 retry 与请求执行混合，都会增大计时路径工作。 |

源码：

- vLLM：`vllm-main/benchmarks/backend_request_func.py:367-460`。
- GuideLLM：`guidellm-main/src/guidellm/backends/openai/http.py:339-403`、
  `guidellm-main/src/guidellm/scheduler/scheduler.py:64-159`。
- EvalScope：`evalscope/evalscope/perf/plugin/api/default_api.py:122-238`、
  `evalscope/evalscope/perf/core/strategies/closed_loop.py:17-147`、
  `evalscope/evalscope/perf/core/strategies/open_loop.py:90-195`。
- AISBench：`benchmark/ais_bench/benchmark/models/api_models/base_api.py:171-205`、
  `benchmark/ais_bench/benchmark/models/api_models/base_api.py:282-312`。

## 风险与最优演进

需要以数据验证的风险：

1. 每个 transport buffer 都会分配 `ReceivedChunk` 并穿过线程安全 queue；极高 chunk
   rate 时，queue/handoff 可能成为瓶颈。
2. 被故意拆碎的 SSE event 走 `buffer + chunk`，正确且受 1 MiB 上限约束，但会复制。
3. decoder worker 数量是 `min(concurrency, cpu_count)`；在 token firehose 下可能按
   设计以 overload 失败。
4. `iter_any()` 的 buffer 时间戳没有 sub-buffer 精度，这是观测边界而不是缺陷。

未来 constant-rate/Poisson 调度应作为独立 Scheduler Plugin 实现：使用 absolute
monotonic dispatch target、sleep 到目标时间、限制创建但未结束的 task 数；继续只通过
`TrialController` 和 `SessionRunner` 交互。不要把 retry、rate 或 admission 策略放入
`OpenAIChatRuntime`。

## 测量门槛

已有 local-loopback streaming benchmark，本轮修正其真实调度链路、统计和进程隔离。
基准必须使用生产 `HttpTransport`、`OpenAIChatRuntime`、decoder pool 和可控 aiohttp
SSE server；不要用外部模型服务测客户端开销。

每个点 warm-up 后至少运行三次，扫描：

- `C = 1, 8, 32, 128` 和目标生产并发；
- 真实 token cadence 与密集 firehose cadence；
- 完整 SSE event、分裂 `data:` event、单 buffer 多 event；
- 小/常规/mmap-backed 大 prompt；
- SSE、non-stream JSON，以及范围内的 live multi-turn。

每个点记录：

| 指标 | 用途 |
| --- | --- |
| offered/admitted/completed Session、raw chunks/s | 发现 admission 或 drain 丢失。 |
| `StreamDecoderOverloaded` | 支持的点必须为零。 |
| CPU time、RSS | 区分客户端和 target server 饱和。 |
| first/last output、completion p50/p95/p99 | 验证计时路径。 |
| event count、output chars、usage | 验证吞吐没有牺牲解析正确性。 |
| raw-drain baseline 与完整 decoder 吞吐 | 隔离 HTTP 与 parse/framing/handoff 开销。 |

一个点被接受的条件：三次运行均 zero overload、event/character count 精确、内存有界，
且完整 decoder 在相同 `C`、正文、cadence、fragmentation 下的吞吐距离 raw-drain
baseline 不超过 5%。超过 5%、raw drain 健康时 p99 接收时延显著增长，或目标 offered
rate 前客户端持续占满一个核心，必须先 profile。

5% 是 review threshold，不是通用 SLA。验收记录必须附带硬件、Python/aiohttp/orjson
版本、payload shape、event cadence 和目标速率。

## 升级顺序与 Go 触发条件

1. 对失败点 profile，拆分 `iter_any`、`StreamDecoderPool._offer`、queue contention、
   framing、`orjson`、continuation assembly、Hook/metrics 的 CPU 和 allocation。
2. 只优化已证实热点，并保持每个原始 buffer 一个 receive timestamp、有界 fail-fast
   backpressure。候选项包括批量 decoder dequeue、减少 per-buffer allocation、改进
   partial-line buffer。
3. 重新跑同一矩阵。只有 raw drain 能通过而完整 decoder 仍不能达到要求时，才评估
   窄范围 native **in-process** parser。
4. 仅当三次可复现 profile 均证明瓶颈是无法在进程内消除的 Python runtime overhead，
   才考虑 Go。

Go sidecar 不是 drop-in 优化：请求开始/接收时间会在 Go 时钟域产生，而 metrics、Hook、
lifecycle、SQLite 仍在 Python；IPC 不应计入 TTFT/E2E，却会改变 admission 和取消。
整个 engine 迁移到 Go 又会复制 Stage Plugin/Hook 架构，是产品重写而不是局部性能修复。

## 立即行动

保持当前 executor/scheduler。先实现并运行 local-loopback benchmark，用记录到的
saturation envelope 决定是否需要窄范围优化；当前没有迁移 Go 的证据。
# Executor + Scheduler 当前工作树性能验证结果

日期：2026-09-02。工作树：`/Users/zcw/.codex/worktrees/0876/perf-benchmark-refactored`。

> 本节是本轮实测结论，覆盖下方早期源码调研中的性能推断和语言选择。早期内容仅保留为设计背景，不作为验收成绩。未提交或合并代码，未将 Go 接入生产插件。

## 1. 决策与未完成项

**不能认定当前 Python 路径通过约定的短窗口基线。** 三轮 `full` 的 loop lag p99 为 **13.255、14.083、14.158 ms**，均超过 10 ms；第二轮 `multi` 也超限。吞吐、计数及正常持久化通过，并不抵消计时精度门槛失败。

**Go HTTP/SSE 子进程 + 现有 Python 调度/结果链路，在正常路径上达到目标。** 三轮 `full` 的 Python 控制侧 p99 为 **2.168、2.170、2.171 ms**，Go 调度侧为 0.464、0.499、0.524 ms；吞吐约 19.96k event/s。120 秒正常路径也通过。不是用 Go raw-drain 代替完整对照。

推荐方向是 **HTTP/SSE 执行数据路径迁至 Go，保留 Python Scheduler、Stage Plugin、Hook、Metrics 和 SQLite**。这是当前实测支持的方向，不是对所有硬件或所有可能 Python 优化的最优性证明。

**尚不能把对照程序直接投入生产：**

- 2000 并发触发 Metrics 的 8192 条队列过载，两种语言均受影响，不能靠换语言或静默丢记录解决。
- 极限负载暴露了 `BufferError: cannot close exported pointers exist`。后续复现表明 Python 路径也可能出现，并非 Go 独有。
- Go 极限取消路径出现终态未由调用方回收的情况。新计数明确标为 `unresolved`，不把未知计为成功或“零取消”。
- 本轮仅增强诊断，保留首个 writer 错误并单列 cleanup 错误；**尚未修复上述资源释放/取消回收机制，已请求确认**。迁移前必须处理。
- 本轮 `--payload-bytes 4096` 指输入消息 JSON 为 4096 B；含协议参数后的实际 HTTP 正文为 **4186 B**。这是略重于 4 KiB 的负载，不应写成“HTTP 正文恰好 4096 B”。raw/full 的正文长度和 SHA-256 一致性已有行为测试。

## 2. 环境与测量边界

| 项目 | 实际环境 |
| --- | --- |
| 硬件 | Apple M4，10 个逻辑 CPU，16 GiB RAM |
| 系统 | macOS 26.6.2，arm64 |
| Python | CPython 3.12.9 |
| 网络库 | aiohttp 3.14.1，orjson 3.12.0，uvloop 0.22.1 |
| 聚合/持久化 | DuckDB 1.5.5，PyArrow 25.0.1，SQLite 3.47.1 |
| 测试 | pytest 9.1.1 |
| Go | go1.26.6 darwin/arm64 |
| 文件描述符限制 | 1048575 |
| 网络 | 本机 127.0.0.1 HTTP/1.1 TCP，无 TLS，无真实模型服务 |

未绑定专用 CPU，也未隔离 macOS 的其他后台负载。结果只代表本机当前环境。

- 服务端独立进程，每个客户端场景独立进程；Go 对照另有一个执行子进程。各正式场景串行运行，未与普通测试并行。
- 每请求 64 个非空输出事件，每事件 8 个字符，包含一个多字节 UTF-8 字符；该 fixture 的完整输出 SSE record 为 56 B。事件率不是通用模型 token/s。
- 正式短窗口：预热 5 秒，测量 20 秒，每个场景三次。区间结束停止新 admission，排空已开始的请求。
- 服务端按每请求绝对 deadline 发事件；没有逐事件跨进程共享锁。结束后汇总实际事件数、写入耗时与调度滞后。
- 网络读取次数、字节数、非空语义事件数分别记录。分片跨 buffer 时完整 framing，不对每个 buffer 做简单子串计数。
- HTTP 时间加权并发独立于 Session 准备/ready 状态。Python 使用 transport 区间，Go 使用 Go 内部记录的 HTTP 区间，均按测量窗口裁剪。
- 客户端 CPU 是测量窗口内进程 CPU 秒；Go 总 CPU 是 Python + Go。服务端输出中的 CPU 是进程累计值，不能直接除以测量窗口冒充同口径 CPU。
- RSS 的区间采样来自高水位，而非瞬时 RSS；收尾后另读实际 resident RSS。两个进程的峰值之和不是同步采样的总 RSS 峰值。
- Profiling 与正式验收分开。首个正文指纹只计算一次，额外采样和诊断均在基准程序，不添加生产高频 Hook 或日志。

### 三项术语修正

1. 后台线程解析不等于完全隔离。`orjson.loads` 在调用期间持有 GIL，可能推迟 Python event loop 的收包处理。[orjson 反序列化说明](https://github.com/ijl/orjson#deserialize)
2. `iter_any()` 之后的时间戳是**应用读取观察时刻**，不是网卡或内核到达时刻；提前于 JSON 解析，也不能消除“读取前已经被调度延迟”的误差。[aiohttp Streaming API](https://docs.aiohttp.org/en/stable/streams.html#asynchronous-iteration-support)
3. `memoryview` 可以避免应用层重新拼接大正文，不代表 HTTP/TLS/socket 全路径零拷贝。当前 Go 对照还包括正文拼接、IPC 序列化和复制，其成本已经进入完整运行。

“解码后回填”指 SSE framing 与 JSON 解析后，确定哪个事件包含实际输出，再把**此前记录的读取时间**关联到 first/last output、事件样本、字符数和 usage；不是模型 decode，也不是把解析完成时间当作 token 到达时间。一个网络 read 可以包含多个事件，一个事件也可能跨多个 read。

## 3. 场景覆盖与实现

| 场景 | 实际路径 |
| --- | --- |
| raw | 相同 Python HttpTransport、PreparedBody 和请求准备；仅做 fixture framing/计数/usage 校验 |
| single | 真实 OpenAIChatRuntime 单轮流式请求，不包含 Metrics/SQLite |
| multi | 真实两轮 live 续接，上一轮实际输出进入下一轮 messages；服务端确认 live 请求 |
| full | 真实 ClosedLoopScheduler、ready window、ExecutionEngine、StandardMetrics、SQLiteSaver |
| hook | single 加 `request.completed` 空 Hook；不是每 SSE 事件订阅压力测试 |
| Go 对照 | 保留 Python 的准备、真实 Scheduler/Engine/Metrics/Saver，替换基准私有执行适配器；raw 仍是共同的 Python 控制组 |

本基准不覆盖 loader/normalization/selector/exporter 的吞吐，也不等于运行完整产品所有入口。Go helper 是基准私有代码，不是生产 Executor Plugin。

- 当前工作树已执行 `codegraph init --yes /Users/zcw/.codex/worktrees/0876/perf-benchmark-refactored`，使用当前索引追踪调用链，没有复制其他 checkout 的索引。
- 生产 Stage Plugin 契约、配置、指标公式和 SQLite schema 未改变。
- 复用已有 aiohttp/orjson/uvloop/测试依赖；Go helper 只使用标准库，临时编译，未新增 Go 模块依赖。
- Metrics/Saver 默认仍为每队列 8192 条、每批最多 100 条；32 条批次仅在实验参数中比较，没有落地生产。
- `failed/cancelled/succeeded` 是进入记录回调的 Turn 终态；`transport_outcomes` 是独立的 transport 尝试终态。过载后两者不能混为一谈。
- 主故障、writer rejection、cleanup 错误、未回收终态都显式保留。不能用瞬时队列占用为 0 推断没有过载。
- SQLite 在独立 reader 连接上查询已提交 Turn，确认运行中已有真实提交，而不是仅有入队记录。

## 4. Python 正式三轮结果

| 轮次 | 场景 | event/s | loop lag p99 ms | HTTP 平均并发 | CPU 核 | 客户端 RSS 峰值 MiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | raw | 19795.00 | 6.769 | 995.72 | 0.363 | 136.92 |
| 1 | single | 19882.70 | 6.000 | 996.58 | 0.502 | 136.20 |
| 1 | multi | 19756.65 | 8.290 | 992.45 | 0.494 | 140.59 |
| 1 | full | 19739.70 | 13.255 | 993.37 | 0.600 | 281.59 |
| 1 | hook | 19891.70 | 4.562 | 996.91 | 0.502 | 135.81 |
| 2 | raw | 19839.00 | 3.700 | 997.09 | 0.354 | 136.19 |
| 2 | single | 19899.35 | 5.216 | 997.24 | 0.492 | 135.94 |
| 2 | multi | 19699.80 | 15.916 | 990.15 | 0.490 | 142.02 |
| 2 | full | 19757.05 | 14.083 | 993.41 | 0.595 | 285.72 |
| 2 | hook | 19862.90 | 6.671 | 995.87 | 0.485 | 136.13 |
| 3 | raw | 19744.40 | 6.857 | 994.82 | 0.366 | 133.31 |
| 3 | single | 19879.10 | 5.722 | 996.10 | 0.490 | 135.61 |
| 3 | multi | 19777.30 | 7.566 | 992.24 | 0.493 | 139.72 |
| 3 | full | 19787.85 | 14.158 | 994.42 | 0.612 | 285.23 |
| 3 | hook | 19867.80 | 5.268 | 995.94 | 0.499 | 135.89 |

三轮正常运行均无请求失败、取消、decoder overload 或计数错误；full 每轮启动 1000 个 scheduler worker，运行中提交 4000 个 Turn，结束后提交 8000 个 Turn。失败项是 `full` 三轮与 `multi` 第二轮的 loop lag，不能改用平均值掩盖。

## 5. Python 最小方案与诊断

| 方案 | 轮次 | event/s | loop lag p99 ms | CPU 核 | 结果 |
| --- | --- | ---: | ---: | ---: | --- |
| 单 decoder | 1 | 19778.75 | 13.020 | 0.568 | 未达到 10 ms 门槛 |
| 单 decoder | 2 | 19714.55 | 16.759 | 0.553 | 未达到 10 ms 门槛 |
| 单 decoder | 3 | 19747.90 | 14.951 | 0.578 | 未达到 10 ms 门槛 |
| 32 条批次 | 1 | 19828.90 | 10.127 | 0.667 | 未达到 10 ms 门槛 |
| 单 decoder + 32 条批次 | 1 | 19789.55 | 11.743 | 0.623 | 未达到 10 ms 门槛 |
| 单 decoder + 32 条批次 | 2 | 19695.45 | 15.790 | 0.608 | 未达到 10 ms 门槛 |
| 单 decoder + 32 条批次 | 3 | 19795.95 | 12.842 | 0.632 | 未达到 10 ms 门槛 |

这些方案均未稳定达标，因此未修改生产线程数或 batch size。

轻量采样运行观测到：offer p99 约 3.542 us，单次 sampled decode CPU p99 约 6.583 us，读取到解码的等待 p99 约 7.482 ms；Metrics/Saver 批处理线程 CPU p99 约 8.471/4.671 ms。还观测到较长 GC 停顿。

这些诊断样本覆盖预热、测量和收尾，不应把某次 GC 或批处理 wall time 直接认定为测量窗口内的唯一原因。带 cProfile 的运行明显放大了延迟，不作为验收成绩。

证据支持“高频收包、线程交接、共享 GIL、生命周期及结果处理的叠加影响”，不支持“单次 JSON 解码就是唯一瓶颈”。没有证明所有可能的 Python 优化均无效；也没有为达到门槛而加入人为降速、丢核心事实或放宽阈值。

## 6. Go 完整对照正式三轮结果

| 轮次 | 场景 | event/s | Python lag p99 ms | Go lag p99 ms | HTTP 平均并发 | 两侧 CPU 合计核 | RSS 峰值 Python / Go MiB |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | raw (Python) | 19811.90 | 4.728 | n/a | 996.18 | 0.350 | 136.31 / n/a |
| 1 | single | 19946.25 | 2.188 | 0.548 | 997.84 | 0.608 | 118.72 / 146.66 |
| 1 | multi | 19952.55 | 2.168 | 0.504 | 998.25 | 0.617 | 141.06 / 156.27 |
| 1 | full | 19961.10 | 2.168 | 0.464 | 998.28 | 0.695 | 270.88 / 147.91 |
| 1 | hook | 19962.85 | 2.189 | 0.590 | 998.88 | 0.611 | 119.06 / 150.09 |
| 2 | raw (Python) | 19767.05 | 4.523 | n/a | 995.81 | 0.342 | 136.61 / n/a |
| 2 | single | 19970.80 | 2.157 | 0.503 | 999.08 | 0.616 | 118.52 / 149.17 |
| 2 | multi | 19956.25 | 2.173 | 0.535 | 998.46 | 0.608 | 141.78 / 156.42 |
| 2 | full | 19956.75 | 2.170 | 0.499 | 998.02 | 0.700 | 288.95 / 147.67 |
| 2 | hook | 19951.70 | 2.178 | 0.540 | 997.93 | 0.603 | 119.08 / 145.97 |
| 3 | raw (Python) | 19786.65 | 5.237 | n/a | 995.42 | 0.356 | 137.33 / n/a |
| 3 | single | 19968.15 | 2.169 | 0.755 | 998.73 | 0.613 | 118.86 / 148.53 |
| 3 | multi | 19949.75 | 2.162 | 0.636 | 998.21 | 0.620 | 137.38 / 156.72 |
| 3 | full | 19952.75 | 2.171 | 0.524 | 998.14 | 0.694 | 282.23 / 148.75 |
| 3 | hook | 19939.05 | 2.149 | 0.597 | 997.48 | 0.612 | 119.16 / 147.16 |

| 轮次 | Python full/raw | Python hook/single | Go full/raw | Go hook/single |
| --- | ---: | ---: | ---: | ---: |
| 1 | 99.72% | 100.05% | 100.75% | 100.08% |
| 2 | 99.59% | 99.82% | 100.96% | 99.90% |
| 3 | 100.22% | 99.94% | 100.84% | 99.85% |

Go 三轮 full 的运行中/最终提交数同样为 4000/8000；无 writer 故障、decoder overload、计数错误或 Hook 丢弃，IPC pending 在关闭后为 0，子进程退出码为 0。

Go 的 full CPU 合计约 0.694-0.700 核，高于 Python 的约 0.595-0.612 核；两个进程 RSS 峰值之和约 419-437 MiB，Python 单进程约 282-286 MiB。不能把 Go 仅剩 0.15 核的 Python 控制侧 CPU 当作整个客户端成本。

Go 内部使用自身单调时钟计算 HTTP/输出事件时间差；启动时以五次握手中最短 RTT 建立 Python 本地时间线投影，三轮 full 对齐不确定度约 0.018-0.022 ms。TTFT/ITL/E2E 的时间差不通过跨运行时绝对时钟直接相减获得。

`http_to_lifecycle_gap_p99_ms` 包括正文 IPC、Go 处理/回传和 Python 恢复的总额外时间，且覆盖预热/排空，不是纯 IPC 单向延迟。full 三轮约 102-119 ms；这些成本也影响 admission 和实际 HTTP 占用，没有被从完整链路删掉。连接复用率没有单独计数，因此不能把两侧 CPU 差完全归因于语言或 JSON 库。

### 服务端反压信号

| 路径 | 轮次 | 前半段平均 write ms | 后半段平均 write ms | 后半段 <= 1.5 x 前半段 + 0.2 ms |
| --- | --- | ---: | ---: | --- |
| python | 1 | 0.001715 | 0.001799 | 通过 |
| python | 2 | 0.001653 | 0.001747 | 通过 |
| python | 3 | 0.001713 | 0.001772 | 通过 |
| go | 1 | 0.003622 | 0.003692 | 通过 |
| go | 2 | 0.003437 | 0.003547 | 通过 |
| go | 3 | 0.003656 | 0.003403 | 通过 |

该指标是应用写入耗时信号，不是精确网络时延。正式基线各场景均通过对应检查。

## 7. 容量扫描

每点一次，预热 5 秒、测量 20 秒；1000 并发 x 20 event/s 使用前述正式三轮，不重复列出。高负载扫描不是额外硬性承诺，也不是精确的最大容量证明。

| 并发 | 每路 event/s | 场景/执行路径 | 实际 event/s | Python lag p99 ms | HTTP 平均并发 | 判定 |
| --- | --- | --- | ---: | ---: | ---: | --- |
| 500 | 20 | raw/python | 9946.75 | 2.808 | 498.92 | 本次测量通过对应检查 |
| 500 | 20 | full/python | 9943.90 | 3.694 | 498.65 | 本次测量通过对应检查 |
| 500 | 20 | full/go | 9971.95 | 2.167 | 498.68 | 本次测量通过对应检查 |
| 2000 | 20 | raw/python | 39322.40 | 14.129 | 1985.97 | loop lag 超限 |
| 2000 | 20 | full/python | 无有效测量 | n/a | n/a | Metrics 队列过载 |
| 2000 | 20 | full/go | 无有效测量 | n/a | n/a | Metrics 队列过载 |
| 500 | 50 | raw/python | 24836.55 | 1.969 | 498.67 | 本次测量通过对应检查 |
| 500 | 50 | full/python | 24849.95 | 3.763 | 498.52 | 本次测量通过对应检查 |
| 500 | 50 | full/go | 24926.15 | 2.152 | 498.83 | 本次测量通过对应检查 |
| 1000 | 50 | raw/python | 49300.15 | 9.813 | 994.76 | 本次测量通过对应检查 |
| 1000 | 50 | full/python | 48479.00 | 54.182 | 980.76 | loop lag 超限 |
| 1000 | 50 | full/go | 49796.40 | 2.121 | 996.95 | 本次测量通过对应检查 |
| 2000 | 50 | raw/python | 91857.80 | 108.827 | 1926.69 | raw 不足目标 95% |
| 2000 | 50 | full/python | 无有效测量 | n/a | n/a | Metrics 队列过载 |
| 2000 | 50 | full/go | 无有效测量 | n/a | n/a | 清理失败，原始异常被覆盖 |

关键结论：

- Python 在 500 并发 x 50 event/s 下通过本次检查，但在 1000 并发 x 20 event/s 的正式短窗口失败。并发/完成突发形状与事件率都影响结果，不能只给一个“最大 event/s”。
- Go 在 1000 并发 x 50 event/s 的一次扫描达到 49,796.4 event/s，Python/Go lag p99 为 2.121/0.394 ms。相对 20k 基线有约 2.5 倍事件率的已测点，但未做该点三轮认证。
- 2000 并发的 full 在预热期就发生 Metrics queue rejection。测量期的零吞吐、低 lag 和 `queue_peaks=0` 只是失败后空闲，绝不是性能通过。
- 2000 并发 x 50 event/s 的 raw 仅 91,857.8 event/s，即目标的 91.86%。按规则该点不能认证客户端容量；不能把环境/控制组不足反推为某语言的确定极限。
- 已测并发范围与失败点给出边界区间，不外推精确最大并发；没有增大 8192 容量来隐藏结果链路过载。

### 过载诊断复现：取消与资源问题

追加复现仅用于错误路径诊断：预热 5 秒、测量 1 秒，不作为容量或延迟成绩。

| 路径 | 每路 event/s | transport 尝试 | 已知成功 | 已知取消 | 终态未知 | 已提交 Turn | mmap 关闭错误 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| python | 20 | 3286 | 2000 | 1286 | 0 | 1623 | 有 |
| go | 20 | 3448 | 1454 | 15 | 1979 | 1449 | 有 |
| python | 50 | 2223 | 2000 | 223 | 0 | 2000 | 本次未出现 |
| go | 50 | 3548 | 1554 | 15 | 1979 | 1549 | 有 |

这里 `unresolved` 不等于成功，也不能全部解释为取消。Go IPC pending 清空，只证明回执/future 清理，不证明调用方已经处理完终态。

代码与现象提示：取消回执等待可能再次被取消；错误回溯也可能延长 prepared body/memoryview 的寿命。这是待进一步验证的原因分析，不是已完成修复。基准现在保留首个 Metrics 错误与次生 cleanup 错误，避免后一异常覆盖前一异常。

## 8. 120 秒观察

| 路径 | event/s | Python lag p99 ms | Go lag p99 ms | HTTP 平均并发 | 成功 Turn | 中途 / 最终提交 | 窗口内 Python RSS 高水位首 / 尾 MiB | Python 全程峰值 / 清理后 resident MiB |
| --- | ---: | ---: | ---: | ---: | ---: | --- | --- | --- |
| python | 19872.90 | 7.665 | n/a | 997.06 | 39000 | 19784 / 39000 | 212.19 -> 271.81 | 598.97 / 546.20 |
| go | 19966.59 | 2.177 | 0.493 | 998.64 | 39168 | 20000 / 39168 | 199.73 -> 270.14 | 585.19 / 532.41 |

两条正常长时路径无 writer/decoder 故障。Go 有 39,168 次 transport 尝试与成功，失败、取消、未知均为 0；正常收尾 ready、HTTP、decoder、response trace 与 Go pending 检查均清空。

Python 长时聚合 p99 为 7.665 ms，不能据此覆盖三次 20 秒窗口的失败。请求相位和突发随运行变化是合理解释之一，但没有通过额外受控实验将其认定为唯一原因。

窗口内 Python RSS 高水位约从 200-212 MiB 增至 270-272 MiB；全程峰值约 585-599 MiB，明显更多增长出现在排空/最终聚合收尾区间。该链路保留聚合用 metadata/ITL 数据，native allocator 也不保证归还全部 RSS。高水位本来就不能下降，不能把它直接当成泄漏曲线。

正常路径的资源关闭证据与已知的过载 mmap 关闭失败应分开报告。未做完整 heap/allocator 归因，因此不声称已经证明不存在任何内存泄漏；本基准也不覆盖任意规模 PreparedCorpus 预建 metadata 的内存。

## 9. 生产迁移方案

1. **先处理异常生命周期。** 明确 prepared body/mmap view 的所有者，确保未执行、已发送、准备中被取消、重复取消、writer 故障各分支都能释放；不能依赖异常对象被 GC。IPC 接收/事实回收不能依赖请求协程一定恢复，首个错误不能被 cleanup 错误覆盖。
2. **保持 Scheduler 在 Python。** 保留真实 closed-loop、并发 C、ready C、Session 串行 Turn、Stage Plugin + Hook 边界。Go 对照证明正常目标下不必先重写 Scheduler。
3. **Go 拥有 HTTP 与 SSE 热路径。** 每个运行的 worker 生命周期明确，负责连接、字节读取时间、framing/JSON、输出事件语义、usage、取消及结束；保留有界 admission/控制消息能力，不为每个 SSE 事件做一次跨语言调用。
4. **准备仍在入队前完成。** 正文和 IPC 元数据的准备不混入请求计时路径；当前对照的复制型 IPC 不是最终大正文设计。生产方案应使用 sealed BlobStore 的只读共享资源描述或等价的分段正文机制，并明确关闭顺序，避免重复复制 1 MiB 正文。不称其端到端零拷贝。
5. **计时与指标不改定义。** Go 内计算时间差；跨时钟仅做有不确定度的时间线投影。实际 HTTP in-flight 与 Python active Session/IPC 等待分离；不能把控制侧活跃数写成网络并发。Metrics/Saver 继续处理事实、公式与 SQLite，不把计算或落盘塞回收包线程。
6. **通过之后一次替换。** 覆盖协议语义、取消/过载、重复运行资源回收及大小正文后，再用 Go 替换生产执行子系统；不引入长期双后端开关、兼容 wrapper 或 fallback。当前 Go helper 仅验证 fixture 的文本 SSE/JSON，不能宣称任意 provider、reasoning/tool-call、TLS 等路径均已具备生产兼容性。

2000 并发的 Metrics 过载需要另做阶段内优化与验证，不能顺带修改固定队列规则或丢弃核心事实。本轮不提交生产迁移代码。

## 10. 验证与复现

已执行：

- `uv lock --check`：通过。
- 普通 `uv run pytest -q`：**180 passed，9 skipped**，无 warning。跳过项为显式启用的真实模型、真实数据集和性能测试。
- Ruff 检查：通过；仅格式化本轮基准/测试文件与 Go helper。
- 独立性能断言：对已完成、逐场景独立进程采集的 15 条 Python 记录与 15 条 Go 对照记录，显式启用原性能测试执行断言，避免重复制造另一组流量。Python 失败（full p99 超限），Go 正常完整链路通过；Go 两侧 lag 与 IPC 退出也检查通过。
- UTF-8/JSON/终止标记跨分片、单 buffer 多事件、角色/空事件、usage、HTTP 错误、流内错误、断连、取消保留部分结果、非流式、1 MiB 级正文、真实 live 续接和 raw/full 正文一致性均有行为测试。
- 极限负载错误路径未通过可靠性要求，详见第 7 节；不能把普通测试通过等同于所有极限路径无缺陷。
- 真实模型 E2E 本轮未启用。

正式矩阵（`--payload-bytes` 为输入消息 JSON 字节数）：

```bash
uv run python benchmarks/client_saturation.py --scenario all --concurrency 1000 \
  --warmup 5 --duration 20 --chunks 64 --rate 20 --repetitions 3 --json

uv run python benchmarks/client_saturation.py --scenario all --concurrency 1000 \
  --warmup 5 --duration 20 --chunks 64 --rate 20 --repetitions 3 --transport go --json
```

从头运行显式性能验收（会重新运行完整矩阵，不是复用历史记录）：

```bash
PERF_BENCHMARK_PERFORMANCE_GUARDRAILS=1 \
  uv run pytest tests/performance/test_client_saturation.py -m performance_guardrail -q -s

PERF_BENCHMARK_PERFORMANCE_GUARDRAILS=1 PERF_BENCHMARK_TRANSPORT=go \
  uv run pytest tests/performance/test_client_saturation.py -m performance_guardrail -q -s
```

长时与诊断：

```bash
uv run python benchmarks/client_saturation.py --scenario full --concurrency 1000 \
  --warmup 5 --duration 120 --chunks 64 --rate 20 --repetitions 1 --transport go --json

uv run python benchmarks/client_saturation.py --scenario full --concurrency 1000 \
  --warmup 5 --duration 20 --chunks 64 --rate 20 --repetitions 1 --profile --json
```

`--cprofile` 是更高扰动的调用 profiling；`--decoder-workers one` 和 `--writer-batch-size 32` 仅用于对照。CLI 的退出码首先表示执行/计数故障；不能仅凭 CLI 退出码 0 声称通过吞吐/lag 验收，应运行性能断言。

基准统计通过 stdout/进程管道返回，临时 SQLite 在运行中真实提交后清理；不生成持久化 JSON snapshot、Turn JSONL 或原始 SSE artifact。

实现入口：[基准程序](/Users/zcw/.codex/worktrees/0876/perf-benchmark-refactored/benchmarks/client_saturation.py)、[Go 私有辅助程序](/Users/zcw/.codex/worktrees/0876/perf-benchmark-refactored/benchmarks/client_saturation_go.go)、[行为与显式性能测试](/Users/zcw/.codex/worktrees/0876/perf-benchmark-refactored/tests/performance/test_client_saturation.py)。

---

# 附：早期源码调研背景

以下内容保留供溯源。关于容量、是否需要 Go 和“隔离/零拷贝/到达时间”的最终表述，以上述实测及限定为准。


## 异常收尾补充：writer 组批截止通知

继续定位 Go + Saver 过载用例未返回结果的问题时，按原参数进行的独立进程回放和原测试模块运行未再次出现挂起；因此，不能仅凭这些通过结果断言原偶发问题已经根治。

另一个可确定复现的共用 writer 缺陷已修复：旧实现的组批计时器仅设置唤醒 Event，消费循环再次比较当前时钟与截止时间。如果计时器回调触发时该比较仍判定未到期，消费循环会清除通知并继续等待；计时器不会再次触发，在没有后续记录时 `flush()` 可以一直挂起。诊断用例提前触发一次计时器，确认超时后仍有 1 条未完成记录且尚未写入。

本次将手工 Event／计时器配合替换为标准库 `asyncio.timeout(0.1)` 与 `Queue.get()`。队列容量仍为 8,192，组批仍最多 100 条、等待窗口仍为 100 ms；不修改 SQLite、指标语义、生产语言或性能参数。新增行为回归直接控制截止回调，避免依赖机器负载才能触发。过载测试遇到空结果时现在先报告子进程 stdout／stderr，不再用 `IndexError` 遮住原错误。

该最小复现证明了组批通知丢失缺陷，不等同于证明它是之前那次 Go + Saver 偶发失败的唯一原因。性能研究和 Go 迁移仍保持暂缓，本轮回归不作为性能容量验收。
