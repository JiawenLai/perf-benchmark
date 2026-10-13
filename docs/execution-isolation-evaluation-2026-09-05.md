# Metrics/Saver 结果进程、释放 GIL 的原生代码与 Go 执行进程评估

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

后续实施与实测见 [结果进程原型验证](result-process-prototype-2026-09-05.md)；下文保留本次方案评估时点的结论。

评估日期：2026-09-05。代码基线：`04ebe7997eb4c29b992cd12a317bc04cc4345598`。
本轮只增加研究文档和 benchmark 原始报告，没有修改生产实现，没有迁移 Executor。

**结论：Go 执行进程目前拥有最强的实测证据；独立结果进程最适合保留当前 Python Plugin
扩展方式；原生化适合已经定位且能够使用紧凑数据表示的局部热点。三者不能仅按语言速度排序。**

面向“准确、高性能、可完整替换 Stage”三个目标，建议先做独立结果进程的最小完整验证，
以本轮 Go 完整路径作为性能参照。若结果进程不能稳定满足原门槛，再依据协议与扩展成本选择
Go 生产化。没有理由先投入全面原生重写，也不预建同时支持三种模式的生产框架。
如果当前唯一决策标准是“哪条路径已经证明能在此正常负载下突破 10ms”，答案是 Go。
独立结果进程目前只是有明确机制依据的设计候选，尚无本项目的性能成绩。

## 当前证据与新一轮对照

当前 `AsyncBatchWriter` 使用单 owner thread；Metrics 的发布回调直接调用 Saver 快照构造。
`_computed()` 构造 Python 结果对象，Saver 再冻结为持久化记录，SQLite Backend 校验和编码。
请求收发、Metrics 和 Saver 仍共享一个 CPython 进程。实现依据：
[writer](../perf_benchmark/pipeline/results/async_writer.py)、
[Metrics](../perf_benchmark/pipeline/results/metrics.py)、[Saver](../perf_benchmark/pipeline/results/saver.py)。

[上一轮验收](observation-acceptance.md)已证明局部优化有效，但 off/on 均未稳定低于 10ms。
这说明现有实现仍有干扰，不证明 GIL 是唯一原因，也不能把不同路径的 P99 相减当作某模块耗时。

仓内[历史 Go 研究](http-streaming-executor-scheduler-performance-research-2026-09-02.md)曾报告正常路径
通过，但源码、生命周期修复与 Observation 能力已变化，因此本轮补测当前版本。

固定 C1000、64 个非空输出事件、每路 20 events/s、4096-byte fixture、5 秒预热、20 秒测量；
三组顺序为 Python/Go、Go/Python、Python/Go。六次运行各自启动独立服务端和客户端进程，
Go 组另有执行子进程；运行期间不并行跑测试或其他主动压测。均关闭 Observation。
使用同一个现有 harness，源代码未修改；Go 是 `--transport go` 私有比较路径。

| 组 | Python full：P99 lag ms | Go full：Python P99 lag ms | Go full：Go P99 lag ms |
| --- | ---: | ---: | ---: |
| 1 | 13.577 | 2.398 | 0.322 |
| 2 | 14.206 | 2.331 | 0.429 |
| 3 | 13.185 | 2.096 | 0.343 |

| 三轮中位值 | Python full | Go full |
| --- | ---: | ---: |
| 完成吞吐 requests/s | 300 | 300 |
| 输出事件 events/s | 19,414.70 | 19,905.45 |
| 实际 HTTP 平均在途数 | 973.76 | 995.38 |
| Python event-loop lag P99 ms | 13.577 | 2.331 |
| TTFT P99 ms | 94.579 | 66.748 |
| E2E P99 ms | 3,235.611 | 3,218.618 |
| 客户端所有进程 CPU 合计核数 | 0.582 | 0.648 |
| 进程 RSS 高水位之和 MiB | 353.27 | 419.44 |

六轮均完成 8000/8000 请求，运行中提交 4000、最终提交 8000 Turn；正文 fingerprint 完全相同。
无 failed/cancelled/accuracy error/decoder overload/writer error，目标在途比例 ≥95%，源端前后半段
写入耗时增长符合既有阈值，资源清理通过；Go pending 清零且退出码为 0。
Go 三轮两侧 lag 均通过 10ms 数值检查；Python 三轮均未通过。
CPU 按测量窗口两侧进程 CPU 秒求和；RSS 是各进程生命周期高水位之和，**不是同一时刻的总 RSS峰值**。

Go 的 `http_to_lifecycle_gap_p99_ms` 为 415.443 / 170.188 / 178.394ms。
这个量包含正文交接、执行前等待、回传与 Python 恢复等成本，并覆盖预热/排空，不是纯 IPC
单向延迟，也不是稳态下一 Turn 延迟。但它明确表明：低 lag 不等于跨进程交接免费。
跨时钟握手报告的不确定度为 0.032 / 0.041 / 0.045ms，仅说明启动时投影质量，不能充当长期漂移证明。

本轮只验证一个正常、单 Turn 的文本 fixture 场景。未重跑完整五路径 guardrail、长输出、真实模型、
长时与故障矩阵，未形成五轮 TTFT/E2E 配对 bootstrap 结论。
现有 harness 明确不支持 `--observation --transport go`，所以不能宣称当前 Go 路径已通过
Observation 验收。更高 events/s 不能解释为模型 token/s。

[六轮原始记录及数值检查](../benchmarks/reports/execution-isolation-04ebe79.json.gz)。复现单轮：

```bash
uv run --extra observation python benchmarks/client_saturation.py \
  --scenario full --concurrency 1000 --warmup 5 --duration 20 \
  --chunks 64 --rate 20 --repetitions 1 --transport python --json

uv run --extra observation python benchmarks/client_saturation.py \
  --scenario full --concurrency 1000 --warmup 5 --duration 20 \
  --chunks 64 --rate 20 --repetitions 1 --transport go --json
```

安装 observation extra 不代表开启 Observation。复现配对时按上述交替顺序运行三组，保留全部轮次。
环境记录见原始报告；本机 Go 为 go1.26.6 darwin/arm64，Python 为 3.12.9。

## 方案 A：Metrics/Saver 共同进入一个独立结果进程

```mermaid
flowchart LR
    A[请求进程：Scheduler / Engine / Executor] -->|不可变事实批次| B[独立结果进程：Metrics Host + Plugin]
    B --> C[Saver Host + Plugin]
    C --> D[唯一 SQLite]
    C -->|提交确认或故障| A
    D --> E[独立 Observer / ResultReader]
```

它移走的是指标计算、结果对象构造、Saver 快照、校验、编码和数据库写入。
Python Executor 的收流、解码和 Engine/Collector 构造冻结事实仍在请求进程中。
因此能隔离结果侧 Python GIL 竞争，不能消除请求进程自身全部开销或共享硬件竞争。
[Python multiprocessing](https://docs.python.org/3/library/multiprocessing.html)确认进程方式避开共享 GIL。

Metrics 与 Saver 放在同一个结果进程，继续保持独立 Stage 和原来的两级处理契约。
不要把它们拆成两个子进程，否则计算后膨胀的指标对象还要再次跨进程传输。
Observer 保持独立，因为其故障只影响诊断，而结果进程故障必须使 Run 失败。

主要收益是可以保留现有 Python Metrics/Saver 业务实现，隔离也覆盖未来较重的自定义 Metrics Plugin。
相比 Go，请求正文不需要为此跨进程，live continuation 仍只存在当前 SessionRunner，
请求时钟与协议实现也不必迁移。Python 3.12 的 perf_counter 是 system-wide；同机请求进程
产生的纳秒时间事实可以原样传给结果进程，后者不能用 IPC 到达时刻替代。
[Python 3.12 time](https://docs.python.org/3.12/library/time.html#time.perf_counter)

真正的成本集中在 Host 与生命周期，而不是新建一个 Process：

- **构建与配置**：父进程统一解析冻结八个 Stage 设置；选定 Metrics/Saver 的构建需在结果进程
  完成，数据库连接和线程不跨进程继承。当前 StageBinding 保存 Plugin 实例，Coordinator 组装
  需要调整。规范化设置和注入 Registry 的跨进程构建方式需定义，不能假定任意工厂、闭包或
  MappingProxyType 都能直接 pickle。不能悄悄新增 class-path/自动发现机制。
- **事实协议**：传不可变、显式身份的 MeasurementFact、Session/Trial/Run 收尾事实；不同控制消息
  保持必要的先后顺序。Attempt 和 Turn 继续独立。response_samples 仍有真实体积，不能删样本、
  用直方图代替精确分位数，或把原始响应正文混入事实协议。
- **容量**：保留 Metrics 8192 条、Saver 8192 条的记录预算。父侧待发送、pipe 在途、子侧尚未消费
  的事实要纳入明确预算，不能各自额外再容纳 8192 条，更不能把 8192 个批消息当 8192 条记录。
  需要测量实际字节与样本数；仅限制消息数量不足以证明内存有界。
- **组批**：复用每批最多 100 条、首条后最多 100ms 的约束。IPC 前后不能各重新等一次 100ms，
  需要单一组批等待所有者或保留批次 deadline。不要为通信再加入第三套无界缓冲。
- **确认**：接收、Metrics 处理完成、转交 Saver、SQLite 提交是不同进度。
  Metrics flush 仍确认处理和转交；Saver flush 必须收到覆盖相应输入的提交确认。
  一条输入可能产生多条输出，不能简单用两个不同队列的 record count 相等判断完成。
- **失败**：核心队列满、EOF、进程崩溃、编码失败、writer 错误均使 Run 失败；已提交结果保留。
  子进程硬退出后如何登记 Run 失败、确认旧 writer 已退出后由谁拥有最终数据库收尾，需要
  明确合同；不能只让 CLI 返回失败而默认为数据库终态已经同步。当前只读 Reader 不能代替它。
- **取消与收尾**：停止 admission 后保留已执行事实，排空并收取提交确认，再关闭结果进程。
  不使用强杀作为正常 flush，也不在测量窗口中启动进程或做大规模设置序列化。

普通 multiprocessing.Queue 会 pickle 并使用 feeder thread，put 返回不等于处理或提交完成；
强制 terminate 和错误的 join 顺序还可能损坏通信或死锁。应复用成熟 IPC 原语，但应用层可靠
事实合同必须自己明确，不能用 Queue 的名称推导可靠性。
[Python multiprocessing 的 Queue 与进程退出说明](https://docs.python.org/3/library/multiprocessing.html#pipes-and-queues)

建议先用已有依赖和本机有序 pipe/socket 实现批次编码；不要一开始就引入共享内存 ring、通用 RPC
或新的结果存储。父进程编码本身仍会竞争 GIL，必须纳入全路径测量。现有 orjson 的 dumps/loads
调用期间持有 GIL，不能把换成 JSON 管道声称为零干扰。[orjson](https://github.com/ijl/orjson#serialize)

**评估：业务 Plugin 保留程度高，Host/故障合同改动中到高；最适合作为下一项架构验证，尚未证明性能达标。**

## 方案 B：关键路径原生化并实际释放 GIL

这个方案至少要区分两种工作：原生流解析，与原生结果处理。它们针对的热点和影响的扩展接口不同。

| 原生化对象 | 可能收益 | 主要限制 |
| --- | --- | --- |
| SSE framing、UTF-8、JSON 语义提取 | 减少高频输出事件上的 Python 调用与对象分配 | 协议适配不得被公共底座写死；回调 Python Plugin 会重新需要 GIL |
| 精确样本的批量数学计算 | 输入可为紧凑数组，适合脱离 GIL 计算 | 现有 DuckDB/PyArrow 已承担部分计算，必须先量化尚在 Python 的热点 |
| Saver 快照、dict 校验、序列化 | 可能减少 Python 循环开销 | 遍历和创建 Python dict/dataclass 本身仍需 GIL；最难直接变成 nogil |
| 整段结果处理链 | 可减少反复 Python/原生往返 | 需重做数据表示，且不能让任意 Python Metrics/Saver Plugin 自动获得同样隔离 |

**“代码用 C/Rust 写”与“调用期间释放 GIL”是两件事。**现有 orjson 已是原生库，但序列化和
反序列化仍持有 GIL。只给 `_freeze()` 或 `_plain()` 换一层 Cython 包装，可能加速访问，不能
自动消除竞争。[orjson 序列化与反序列化](https://github.com/ijl/orjson#deserialize)

适合的执行形态是：持有 GIL 时固定输入所有权并提取紧凑数据 → 在已有 worker 中释放 GIL
做一段批量原生工作 → 最后重获 GIL，交回少量值或 buffer。避免每条记录/每个 SSE event
反复回调 Python。Cython 的 nogil 标记不会自动释放，PyO3 的 detach 才是显式脱离点；
访问 Python 对象仍受约束。[Cython](https://docs.cython.org/en/latest/src/userguide/nogil.html)、
[PyO3](https://pyo3.rs/main/parallelism)

即使调用释放 GIL，若同步调用发生在 event-loop 线程，该线程仍等待调用返回才能继续跑 coroutine。
所以原生化还需要正确的 worker/异步执行位置，不能仅检查函数上有没有 nogil。
这是执行模型的推论，并非已测收益。

代价包括 Python/原生 buffer 生命周期、异常和取消收口、线程尚未结束时不得释放 mmap view、
多平台 wheel 与编译链、调试及内存安全验证。原生崩溃仍可能终止整个请求进程。
若改变 MetricUpdate/ComputedResultBatch 的数据表示，需要同步更新正式契约及所有实现，
不能通过隐藏 wrapper 形成第二套指标公式或结果事实。

**评估：一个可独立测量的紧凑计算热点可以低成本获益；要根治整段 Python 对象路径的竞争，
改动成本可能比独立结果进程更高。当前没有足够 profile 或原型支持把全面原生化排在第一。**

## 方案 C：独立 Go 执行进程

```mermaid
flowchart LR
    A[Python：Scheduler / SessionRunner] -->|有界 Attempt 命令| B[Go：HTTP / 接收打点 / 协议解码]
    B -->|Attempt 事实与必要 continuation| A
    A --> C[Python：Metrics / Saver]
    C --> D[SQLite / ResultReader]
```

本轮 Go 对照保留真实 Python Scheduler、Engine、Metrics 和 Saver，替换 HTTP/SSE 执行数据路径；
不是 raw drain，也没有将 Scheduler 和整个 Plugin 系统重写为 Go。
[GoDriver/GoRuntime 的实验记录](../benchmarks/client_saturation.py)，以及历史 Go helper 路径 `benchmarks/client_saturation_go.go`（后续已移除）

它把已经开始的请求的网络读取、接收打点、framing/JSON 移出 Python 进程，因而隔离范围比
只迁移结果计算更直接地覆盖请求测量。Python 主线程仍负责 admission、重试和下一 Turn，
所以 IPC 回传或 Python 处理滞后仍可能影响实际负载、取消响应和多轮会话，不能隐去这些间隔。

当前实现不能直接升级为公共生产 transport：

- `GoDriver.execute()` 拼接 body.segments，然后将正文编入 IPC；Go 再解码为 RawMessage。
  这改变当前 mmap 分段发送的复制和工作集，4096-byte fixture 的好成绩不能外推到 1MiB 正文。
  必须验证 active C + ready C 下的正文所有权、IPC 缓冲及内存增长。
- Go 的 `applyEvent()` 硬编码当前文本 choices/delta/content、usage/error，不能代替 Executor Plugin
  的完整协议职责。若要求所有协议策略仍以 Python 回调逐事件执行，会重新引入 GIL/IPC 热路径；
  若协议在 Go 中实现，则该 Executor 实现的协议开发需要 Go 能力。
- Python Stage Plugin 仍可完整替换 Executor，不意味着一个 Go-backed Executor 内部的协议扩展
  可以不加成本地继续只写 Python。公共 HTTP/资源模板与具体协议代码仍要分别归属 runtime 和 Plugin，
  不在公共底座硬编码某个 provider。
- 时钟必须保持同源：Go 内计算 TTFT/ITL/E2E，跨语言绝对时间只做明确的时间线投影并保留校准误差。
  校准误差还影响 Trial 窗口边缘的归属、scheduler lag 和跨进程 observation trace，不能仅验证
  单请求时间差就宣布所有指标等价。Go Time 的 monotonic 信息不会随序列化传递。
  [Go monotonic clocks](https://pkg.go.dev/time#hdr-Monotonic_Clocks)
- 接收时间仍在 Body.Read 返回后、解析前记录。httptrace 的 GotFirstResponseByte 是响应头首字节，
  不能充当 TTFT；SSE 事件也不等同于 token。[Go httptrace](https://pkg.go.dev/net/http/httptrace#ClientTrace)
- Go Context 可以取消 HTTP 生命周期，但“取消意图”和“实际成功/失败/取消终态”仍要分开；
  receiver 拥有回包结清，EOF、重复取消、超时及大正文阻塞控制消息要纳入测试。
  [Go request context](https://pkg.go.dev/net/http#NewRequestWithContext)
- 本轮没有 Go + Observation、真实 TLS/provider、tool-call/reasoning/non-text、多 Turn live continuation
  和极限故障验收。现有测试/历史修复是可复用资产，不能当作本轮生产覆盖证明。

Go 二进制可在 Trial 前启动并复用，发布要覆盖项目支持的平台；不要每请求启动进程。
Go 也有 GC 与调度开销，结果中的 CPU/RSS 必须两侧合计。[Go GC guide](https://go.dev/doc/gc-guide)
生产化时明确哪些扩展能力属于 Go-backed Executor，验证后替换目标实现，不增加长期 fallback。

**评估：当前性能证据最强；时钟、协议扩展、正文与多轮生命周期的生产化成本最高。
适合在协议范围明确且对收流性能有持续高要求时投入。不能因为 fixture 达标就直接接入生产。**

## 取舍与建议的验证顺序

| 维度 | 独立结果进程 | 局部原生代码 | Go 执行进程 |
| --- | --- | --- | --- |
| 本项目当前性能证据 | 尚无原型成绩 | 尚无原型成绩 | 当前 full 正常文本三组达标 |
| 隔离结果 Python 计算 | 是，含自定义结果 Plugin | 仅已原生化部分 | 结果留 Python，但与 Go 收流隔离 |
| 隔离 Python 收流/解码 | 否 | 取决于迁移内容 | 是 |
| 对现有 Python Plugin 的影响 | 业务接口较小；构建/生命周期需调整 | 热点若涉及回调/结果表示，影响较大 | Stage 可保留；具体协议实现需评估 Go 成本 |
| 请求正文跨进程 | 不需要 | 不需要 IPC，仍有 buffer 生命周期 | 当前比较路径会复制传输 |
| 新增核心风险 | 可靠事实协议、预算、提交确认 | GIL 边界、对象所有权、原生崩溃 | 时钟、协议一致性、回传与取消、正文预算 |
| 对机器无关的 10ms 保证 | 无 | 无 | 无 |

成熟工具支持这种分工思路，但不能代替本项目验证：k6 用 Go 能力向脚本提供接口，Vegeta
允许 attack 的结果独立送入 report/plot。前者支持脚本与编译执行能力分离，后者支持执行与
结果分析分离；它们不自动提供本项目的 LLM 时间语义、八 Stage 或 SQLite 提交合同。
[k6 extensions](https://grafana.com/docs/k6/latest/extensions/create/javascript-extensions/)、
[Vegeta](https://github.com/tsenart/vegeta)

建议的下一步是一个明确的决策实验，而不是同时实施三套架构：

1. **先对齐结果进程合同，再做最小端到端原型。** 只移动 Metrics/Saver 的执行归属；保留八 Stage、
   原始时间事实、公式、SQLite 唯一性和既有容量。完成启动、事实流、运行中提交、flush、取消与失败。
   不通过删除事实/延迟到 Trial 结束才计算来换性能，也不提前构建通用进程框架。
2. **和当前 Python/Go 三方同台测量。** 保留 C1000/64 与 C256/256，再补大正文、多 Turn、
   Observation off/on、长时和取消/overload/进程异常。明确测量编码成本、IPC 在途字节、两侧总 CPU/RSS、
   event-loop lag、实际 HTTP occupancy、提交延迟和下一 Turn 衔接；保留原吞吐及 TTFT/E2E 门槛与全部轮次。
3. **按证据选择一次生产实现。** 如果结果进程能在这些场景稳定通过，优先采用它以保持 Python 扩展；
   如果请求侧解码/收流本身仍超预算，结合协议范围评估 Go 生产化。原生方案仅在 profile 确认窄热点、
   批量原生接口与 Python Plugin 合同能同时成立时单独立项。

不承诺未经验证的毫秒数或迁移工期。现有 8000 核心行硬门槛意味着新 Host/IPC 机制也必须计入核心，
不能把公共进程管理藏到具体 Plugin 目录来规避约束。
