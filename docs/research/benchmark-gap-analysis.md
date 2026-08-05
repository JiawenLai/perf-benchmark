# perf-benchmark 与 vLLM、EvalScope Perf、AISBench 差距分析

> 调研日期：2026-08-02
>
> 当前项目基线：`b98611476473601413f55686df37bee070510656` 加当前工作区实际改动
>
> EvalScope 基线：`0e383e5fd2cf20882d14ac6ad3c8cd4e0a72bd95`
>
> AISBench 基线：`0317fdeec7d0fe186657e9d843cb4a6a860731ca`
>
> vLLM 本地目录无 Git 元数据；`vllm/benchmarks/serve.py` SHA-256 为 `5fc51a027ed81ba29a51edf8c7d4f4e5685c22162233a73ec186bd1967d77743`

## 1. 执行摘要

结论先行：`perf-benchmark-refactored` 的主要差距不是压测内核落后，而是若干生产场景和产品化能力尚未补齐。它已经拥有四个对比工具都没有同时做到的基础：有界内存、prepared/selection 冻结、严格配置、统一异步调度、请求/会话/试验事实持久化、公式版本和全链路 manifest。这个基础应继续作为架构主线，不能为了快速补功能退回到“全量请求列表 + 全量 asyncio task + 运行后内存聚合”的实现。

当前项目最值得保留的优势是：

1. 数据读取、规范化、prepared SQLite、selection、运行时 feed 全链路有界，并对源、reader、builder、transform、tokenizer 和 selection 进行指纹化与冻结。
2. 配置、CLI、TOML、Docker/Helm 共用严格模型，未知字段和跨字段冲突可以在发压前失败。
3. deterministic、Poisson、Gamma、历史回放、固定并发、请求率、会话率、多轮会话、warmup、fixed/adaptive sweep 已经统一在一个 `LoadEngine` 生命周期中。
4. embedding、rerank、audio、multimodal、OpenAI chat/completions、MindIE/KTS/Mistral 方言已经存在；多 SLO goodput、cached/new prompt throughput 和 overall/last-30s/drop-first-20% 窗口也已经存在。formula v2 已停止把普通流式 event 误报为投机解码接受率。
5. 结果库保存 run、trial、logical request、attempt、arrival、session、metric point、diagnostics、outbox 等事实，报告可以从事实重新计算，而不是只有一次性摘要。

真正应优先补齐的能力如下。

| 优先级 | 能力 | 主要参照 | 结论 |
|---|---|---|---|
| 核心完成 | 有界 production trace envelope | EvalScope | JSONL、受控 body/model/ID/timestamp、header HMAC 和脱敏已实现；Parquet、动态 header、LoRA route 待扩展 |
| 已完成 | OpenAI Responses API | EvalScope | 已在 protocol seam 中支持 stream/non-stream、usage 和错误映射 |
| 已完成 | sweep/adaptive 每点重复试验与抗噪聚合 | vLLM、EvalScope SLA | 默认三次、稳健统计、有效次数资格和 manifest-safe resume 已实现 |
| 已完成 | 基于占用率的版本化稳态窗口 | AISBench | fixed workload 使用 90% occupancy 的最长连续区间，overall 与 steady 分开投影 |
| 部分完成 | session/trace 指标：首轮 TTFT、cache hit、完整轮次 | EvalScope | 已有首轮/后续轮 TTFT、逐轮 cache 与 incomplete session；TTFAT/eligible 分母仍待服务事实 |
| 已完成 | facts re-projection / `reproject` CLI | 当前结果架构自身 | ADR-0003、typed projection request、v1/v2 metric points 并存和只读 dry-run 已实现 |
| P1 | linear/exponential ramp | vLLM、AISBench | 应扩展 arrival process，逐次生成且 seedable，不预生成 O(N) schedule |
| P1 | trial 前后 `/metrics` 精确诊断 | vLLM | 用服务端 counter 替代 chunk 推断，先支持 speculative/diffusion，再抽象通用采集器 |
| P1 | 有界 timeline/concurrency/RPS 可视化 | EvalScope、AISBench、vLLM | 当前 HTML 偏聚合卡片和直方图，缺少定位排队、升压、抖动和稳态的时序证据 |
| P1 | 多模型/LoRA 路由 | vLLM | 将每请求路由固定到 selection manifest，可做轮询、加权和 seed 随机 |
| P1/P2 | 服务 tokenizer 一致性探针 | vLLM | 可选 strict/warn，比对本地 token count 与 `/tokenize`/usage，记录 hash 和能力，不记录正文 |
| P2 | 分布式 load generator | 无成熟直接参照 | 只应在客户端开销证据证明单进程无法打满服务后建设 |
| P2 | vLLM startup/MM processor 专项 probe | vLLM | 应是独立 engine-specific probe，不应塞入通用 HTTP runtime |
| P2 | 显式第三方插件装载 | AISBench | 仅 composition 前按 allowlist 装载并记录包版本/指纹，运行期仍冻结 |

另外，本轮发现并已修复三个不依赖竞品比较的确定性问题：

1. `discover-comparisons` 已改为只读 canonical SQLite runs 并生成当前可执行的 comparison export plan。
2. speculative acceptance 在 formula v2 中没有服务端 counter 事实时明确为 unavailable，不再从 event 数推导。
3. MySQL run projection 读取 canonical dataset binding，并兼容旧 `dataset.format`。

## 2. 范围与方法

本报告以源码为主要证据，用户提供的 Obsidian 报告只用于定位代码和交叉验证。需要特别说明：给出的 EvalScope 调研报告路径实际与 AISBench 报告相同，因此 EvalScope 结论完全来自源码，没有把 AISBench 报告中的结论误套到 EvalScope。

本次比较覆盖：

- 数据加载、prepared、selection 和复现；
- 负载模型、异步调度、多轮会话和过载行为；
- 协议、生产 trace、多模态与请求语义；
- 指标、稳态窗口、缓存和服务端诊断；
- 事实持久化、报告、可视化和重算能力；
- sweep、容量搜索、分布式与引擎专项 benchmark；
- 当前仓库自身的确定性缺陷和架构余量。

当前项目的非 E2E 验证结果为 `784 passed, 2 skipped`；`uv lock --check`、Ruff、AST/编译检查和 `git diff --check` 均通过。本轮未执行需要 Docker、Ollama、真实模型、网络或 MySQL 的 E2E。

## 3. 四方定位

### 3.1 perf-benchmark-refactored

定位是“可复现、可审计、有界内存的通用 LLM 推理服务压测平台”。核心价值在数据生命周期、统一调度和事实库，不只是产生一份吞吐/延迟摘要。

### 3.2 vLLM benchmark

定位是“围绕 vLLM 引擎的专项 benchmark 工具集”。除在线 HTTP `serve` 外，还有 throughput、latency、startup、MM processor 和服务参数 sweep。它最强的是贴近 vLLM 内部能力和 Prometheus counter，但 Python `serve` 的数据、任务和结果大多全量物化，通用审计能力弱。

### 3.3 EvalScope Perf

定位是“开箱即用、场景广、产品展示完整的服务性能工具”。生产 trace、Responses API、SLA 自动搜索、HTML/Web 历史对比很突出；但数据、open-loop task、百分位和报告多处随请求规模线性增长，事实 schema 和隐私边界不够稳固。

### 3.4 AISBench

定位是“准确性评测 + 服务性能 + 本地模型 + Judge/Agent/多模态”的综合评测框架。数据集、协议、Python 配置和插件生态广，Gamma/ramp/trace/pressure/稳态分析值得借鉴；但服务性能路径仍主要是单机多进程，且大量使用全量数据、共享内存和分散的 JSONL/SQLite 结果。

## 4. 能力矩阵

说明：`强` 表示已经形成完整、可用的主路径；`有` 表示存在但语义或工程完整性有限；`无` 表示本次源码未发现。

| 维度 | perf-benchmark | vLLM Python benchmark | EvalScope Perf | AISBench |
|---|---|---|---|---|
| 严格配置与跨字段校验 | 强 | argparse，运行期校验较多 | 中，dataset 严格但顶层未知字段可能被忽略 | 弱/中，可执行 Python 配置，未知字段宽松 |
| 流式 reader | 强 | 部分 HF streaming，最终仍转 list | 部分 reader 流式，运行前普遍预加载 | 多数 Dataset/list 全量物化 |
| prepared dataset 与原子冻结 | 强 | 无 | 无 | 无 |
| selection manifest/selected ID hash | 强 | 无 | 无 | 无 |
| tokenizer/source/pipeline 指纹 | 强 | 部分 seed；无完整依赖指纹 | 无完整指纹 | Mooncake 局部 seed/cache，依赖不完整 |
| 运行时只读数据 feed | 强，units/bytes 双重有界 | 无，全量 task | 无，open-loop 可无界 | worker 队列部分有界，整体数据/task 非有界 |
| 固定并发 | 强 | `rate=inf + cap` 间接实现 | 强 | 强，pressure 闭环 |
| deterministic/Poisson/Gamma | 强 | 强 | deterministic/Poisson/trace | 强 |
| linear/exponential ramp | 无 | 有 | 无通用 ramp | 有 |
| 原始 timestamp 回放 | 有，历史调度 | timed trace | 强 | 有 |
| 每请求 production trace envelope | 有界 JSONL；受控 body/model/ID/timestamp；header 值脱敏 | body override 有，trace 字段有限 | 强 | 有限 |
| 多轮/session 调度 | 强 | Python `serve` 无 | 有，但仅闭环且全量 conversation | 有，多种 history policy |
| think time/会话率/会话并发 | 强 | 无 | 有限 | 会话率与逐轮 HTTP rate 语义混合 |
| embedding/rerank/audio | 已有 | 已有 | embedding/rerank 已有 | 依协议/任务而定 |
| OpenAI Responses | 强 | 无 | 有 | 无明确实现 |
| 多模型/LoRA 请求路由 | 无系统化能力 | 强 | trace model map | 有限 |
| retry/backoff | session turn 有；独立请求缺 | 无 | 正式请求无 | API 基类有 retry |
| 多 SLO goodput/quality gate | 强 | 强 | SLA 搜索强 | 性能阈值与评测能力广 |
| cached/new prompt 指标 | 强 | prefix/cache 场景强 | cache 指标强 | 有限 |
| first-turn/subsequent TTFT 与逐轮 cache | 有；TTFAT/eligible 分母待补 | 无 session | 强 | 无同等体系 |
| overall/last-30s/drop-first-20% | 已有 | Python 主路径无同等版本化窗口 | 已有 | 无同名窗口 |
| 占用率稳态识别 | 有，occupancy_v1 | 本地 Rust 源有，当前 Python 回退无 | 无 | 有 |
| 精确 speculative/diffusion counter | 无；formula v2 明确 unavailable | 强，抓 `/metrics` 前后差值 | 近似 | 无 |
| normalized result fact store | 强 | 无，扁平 JSON | 中，SQLite 字段不完整 | 弱，JSONL + NumPy BLOB SQLite |
| formula/schema version | 强；ADR-0003 已区分 schema/contract/formula | 无 | 无 | 无 |
| facts re-projection CLI | 有，canonical v5 / contract v2 completed Trial | 无 | 无 | 无 |
| timeline/concurrency/RPS 图 | 不足 | timeline 有 | 强 | 强 |
| fixed/adaptive sweep | 强 | workload/服务联合 sweep 更丰富 | rate/parallel sweep + SLA | pressure/配置组合 |
| 每点 repetitions/聚合/resume/Pareto | repetitions/聚合/resume 已有；Pareto 待补 | 强 | SLA 多次平均，展示较强 | 有限 |
| 多机 load generator | 无 | 无 | 无 | 无；服务压测仅本机多进程 |
| 引擎 startup/MM processor probe | 无 | 强 | 无 | 本地评测广但非同类 probe |
| 正确性/Judge 评测 | 无 | 无 | EvalScope 总框架有 | 强 |

## 5. 分层分析

### 5.1 数据准备、selection 与复现

#### 当前项目优势

当前项目的数据链路是四者中最成熟的：reader 按记录读取，builder 批量写 staging/prepared SQLite，发布时使用临时文件和原子替换；prepared key 包含 source、reader、builder、transform/plugin 和 tokenizer 等依赖。selection 在 SQLite 上完成稳定随机、分组 quota、历史/复合排序，并冻结 selection manifest 和 selected ID hash。运行时通过只读 prepared/selection cursor 喂给引擎，队列同时受 unit 数和 byte 数限制，阻塞文件/SQLite 操作离开 event loop。

关键源码：

- `perf_benchmark/datasets/io/readers.py:26-287`
- `perf_benchmark/datasets/pipeline/__init__.py:84-121,143-180,195-281,328-353`
- `perf_benchmark/datasets/pipeline/builders.py:22-58`
- `perf_benchmark/datasets/pipeline/selection_artifacts.py:11-48`
- `perf_benchmark/datasets/pipeline/selection_plugins.py:69-190`
- `perf_benchmark/datasets/pipeline/feed.py:32-219`
- `tests/test_dataset_memory.py:66-85,148-162`

#### 对比工具不足

- vLLM 的 `BenchmarkDataset.sample()` 合同直接返回 `list[SampleRequest]`，`get_samples()`、到达 schedule、所有 asyncio task 和输出都在内存中保留。ShareGPT 用 `json.load`，custom JSONL 用 pandas 整表读取，timed trace 用 `readlines()`。
- EvalScope 在发压前把单轮请求、多轮 conversation 和 workload trace 全部放入 list；warmup/benchmark partition 会再形成列表副本。
- AISBench 的 Custom/ShareGPT/Synthetic、prompt list、共享内存 pickle 和结果汇总同样大量全量物化。

因此，这一层不需要向竞品“追平”，反而应把现有 prepared contract 作为新增功能的强制入口。生产 trace、Mooncake、LoRA 路由和 ramp schedule 都必须冻结为 prepared/selection 事实或可复现的迭代器，不能绕过现有生命周期。

#### Production trace envelope 已实现的边界

`production-trace` Reader/Adapter Plugin 现已通过既有 prepared/selection/runtime 路径支持
JSONL trace。Reader 用有上限的 `readline(max_record_bytes + 1)` 在 JSON 解码前拒绝超大记录，
配置层禁止显式切换到其他 Reader 绕过限制；batch、prepared SQLite 和 runtime feed 继续受原有
rows/bytes 双重边界约束。相同 source、plugin policy 和 HMAC key fingerprint 产生相同 snapshot ID。

envelope 保留 request ID、timestamp、model、messages、output constraint、allowlist body override、
trace digest、schema/redaction policy 和 header HMAC。Authorization、Proxy-Authorization、Cookie、
Set-Cookie、Content-Type、Content-Length 及全部 hop-by-hop header 都是大小写不敏感的保留字段；
框架保留 body 字段也不能进入 override allowlist。header 原值在 prepare 时丢弃，不写 prepared、
result DB 或日志，也不从 trace 重放；需要实际发送的认证/租户 header 必须由 target middleware
显式配置，且 target 配置优先。HTTP 错误响应在 trace 模式下不保存可能回显正文的 body。

尚未覆盖的是 Parquet trace、逐请求动态 header、LoRA/
endpoint route assignment。它们是 envelope 的扩展，不再是有界 JSONL trace 主路径的缺失。

### 5.2 负载模型与异步调度

#### 当前项目优势

当前项目已经统一支持固定并发、请求率、历史回放、固定活跃会话和会话请求率五类 workload；arrival process 已有 deterministic、Poisson 和 Gamma。`LoadEngine` 记录 offered、due offset、scheduler lag、permit、unmet permit、rejected/expired，且用有界 feed、in-flight、session、context 和 result queue 控制资源。

这比 vLLM/EvalScope 的“为每个请求创建 task 后 gather”、以及 AISBench 的“多进程 + 共享内存 + 保存全部 task”更适合长时间、大规模和服务降速场景。

关键源码：

- `perf_benchmark/core/models.py:18-22`
- `perf_benchmark/config/models.py:430-674`
- `perf_benchmark/engine/load_engine.py:161-295,341-460`
- `perf_benchmark/application/trial_assembly.py`

#### 真正差距：ramp

vLLM 和 AISBench 都有 linear/exponential ramp，当前项目没有。建议把 ramp 设计成 arrival rate 的版本化装饰器，而不是新增第二套 scheduler：

```text
base arrival process
    -> rate schedule(linear/exponential, start, end, duration/requests)
    -> absolute due offset iterator
    -> existing LoadEngine admission/permit lifecycle
```

必须满足：

- 逐次生成 due offset，不预生成 O(N) 数组；
- seed、Gamma shape、ramp mode、起止 rate、时间/请求数基准、算法版本进入 manifest；
- 明确“ramp 按墙钟时间”还是“按请求序号”推进，推荐墙钟时间，避免 vLLM 按请求序号导致服务落后时实际升压曲线失真；
- 报告同时展示 planned rate、offered rate、admitted rate 和完成 rate。

#### 独立请求 retry

当前 retry 生命周期主要覆盖 session turn，独立请求缺少等价的 retry/backoff policy。建议复用 attempt/logical request 事实模型，在 protocol client 外层增加统一 middleware：

- 明确可重试异常、HTTP 状态、最大次数、指数退避、jitter；
- retry 不重新计算 source request/selection identity；
- 每次 attempt 独立落事实，logical request 记录 terminal attempt、attempt/retry count；
- arrival throughput 与 attempt throughput 分开，避免重试被算成新业务请求。

#### 客户端饱和诊断已补齐的本机事实

`client_health_v1` 现在同时记录并可设置门禁：cgroup-aware CPU/RSS、event-loop/dispatch lag、
result queue、进程 FD count/limit/utilization、aiohttp connector limit/utilization、acquired/idle/
waiter 和 connector-owned socket 高水位、连接新建/复用/异常、单次及累计 connection acquisition
wait，以及严格 feed starvation。FD 扫描只在 Trial 边界通过阻塞线程执行；connector 状态是
O(1) 池状态采样；feed starvation 只在调度器有发送能力、缓冲为空且 fetch 返回有效输入时
计数，普通预取和 terminal exhaustion 不计入。

这些事实足以判定某个 Trial 是否可作为 capacity/sweep 点，客户端不健康只令
`capacity_qualified/sweep_qualified=false`，不会改写服务成功率。真实机器的单机最大稳定 RPS
和“是否需要分布式”仍必须在指定模型服务、网络和资源限制下做生产规模 E2E，不能由单元测试
代替。只有证据显示单机无法打满目标服务后，才应设计跨节点时钟、全局 rate 和事实归并。

### 5.3 多轮/session

当前项目的 session 机制是相对 vLLM Python benchmark 的明显优势，也比 EvalScope/AISBench 更适合可审计运行：支持 session concurrency/rate、turn 顺序、think time、上下文策略、错误策略、warmup 和 session 事实。

但当前 session projection 主要输出 duration/count/success，缺少生产 trace 常用的：

- first-turn TTFT；
- subsequent-turn TTFT；
- TTFAT（time to first answer token/first assistant turn，需先给出项目内精确定义）；
- trace/session end-to-end latency；
- per-turn decode TPS；
- cache hit rate；
- eligible cache hit rate；
- completed turns/expected turns 和提前终止原因分布。

EvalScope 的 `trace_metrics.py` 提供了这些指标的产品参考，但其 accumulator 会保存每个 trace/turn，不应照搬。当前项目已经有 `session_id`、`turn_id`、request facts 和 cached token，可以直接通过 SQL/流式投影重算。

如需吸收 AISBench 的 `generated-history`、`ground-truth-history`、`last-turn-only` 三种策略，应把 history policy 固化到配置和 session manifest，并确保 ground-truth 内容仍受正文不落日志/结果库的安全约束。

### 5.4 协议、生产 trace 与多模型路由

#### 已有能力，不是缺口

当前 protocol registry 已注册：

- OpenAI chat/completions；
- OpenAI multimodal；
- OpenAI embeddings；
- OpenAI rerank；
- OpenAI audio；
- MindIE、KTS、Mistral chat。

源码：`perf_benchmark/protocols/plugins.py:45-82`。因此 embedding、rerank、audio、多模态不应再作为优先补齐项。

#### P0：OpenAI Responses API

EvalScope 已实现 `/v1/responses` 的同步/流式解析。当前项目应新增独立 protocol definition，而不是把 Responses 强塞进 chat adapter：

- config 中新增严格 discriminated protocol kind；
- request builder 支持 `input`、instructions、tools、reasoning 和 response format 等受控字段；
- stream parser 显式处理 response lifecycle/event types；
- metric policy 区分“首个协议 event”“首个有效文本/音频输出”和 usage 完成；
- 复用现有 transport、timeout、request ID、attempt 和 result ingestion；
- 添加协议 fixture，覆盖 UTF-8 跨 chunk、CRLF、多 data 行、空/role/usage event 和异常结束。

预期效果：在不修改 engine 的情况下覆盖 OpenAI 新接口及兼容实现，并保持与 chat/completions 相同的事实和质量边界。

#### P0：生产 trace envelope（有界 JSONL 主路径已完成）

已实现流式 bounded JSONL Reader、受控 Adapter Plugin、body/header allowlist、reserved field
拒绝、HMAC/manifest 指纹、per-request model/ID/timestamp/body override，以及 prepared/result/log
脱敏测试。为避免动态凭据进入 prepared，trace header 值不会重放，实际 header 由 target
middleware 提供。Parquet、逐请求动态 header 与 LoRA/router assignment 保留在 P1 扩展范围。

#### P1：多模型/LoRA 路由

参考 vLLM 的 LoRA 随机/轮询压力，但用当前 selection 体系实现：

- `round_robin`、`weighted`、`seeded_random` 三种分配；
- 路由目标可以是 model、adapter、tenant 或 endpoint shard；
- assignment 写入 selection manifest 和 request fact；
- 报告可按 route 重新聚合吞吐、延迟、错误和缓存效果。

#### P1/P2：server tokenizer conformance

当前项目能严格验证本地/bundled tokenizer 指纹和 model-ID 匹配，model preflight 主要检查 `/v1/models`，尚未验证实际服务 tokenizer。建议新增可选 observer：

- `off/warn/strict`；
- 对固定探针或首个脱敏样本调用 `/tokenize`，或比对响应 usage；
- 只保存 probe input hash、本地/服务 token count、endpoint capability、误差和 observer version；
- strict 不一致时在发压前失败；warn 继续但写 diagnostics；
- 不采用 vLLM“探针失败后静默回退”的策略。

#### 方言协议

当前 KTS/Mistral/MindIE 多数复用 OpenAI chat，只有 MindIE 请求 ID header 等少量 override。应根据真实协议测试决定是否补 TGI、Triton、tools、reasoning content、stream usage 和错误体解析；不要只因为 AISBench 有这些 adapter 就全部复制。每种 adapter 必须有协议 fixture 和明确的 token/event 语义。

### 5.5 指标、稳态与服务端诊断

#### 当前优势

当前项目已经有 TTFT、E2E、TPOT、ITL、prefill/decode throughput、丰富分位数、多 SLO goodput、offered/admitted/rejected/expired、attempt/retry、session、cached/new prompt、overall/last-30s/drop-first-20% workload windows。结果投影通过 SQL 和迭代器读取事实，而不是默认 fetchall 全库。

关键源码：

- `perf_benchmark/results/formulas.py:7-90`
- `perf_benchmark/results/projection.py:88-225`
- `perf_benchmark/results/quality.py`
- `perf_benchmark/results/metric_points.py`

#### P0：占用率稳态窗口

固定丢弃前 20% 只能排除一部分预热，无法判断服务是否真正达到稳态。AISBench 的思路是根据 request start/end 事件重建并发占用，选择接近最大/目标占用的稳定区间。建议实现为可重算的 window policy：

```text
window_policy = occupancy_v1
target = configured_concurrency 或 observed_plateau
min_occupancy_ratio = 0.9
min_duration_s = ...
max_gap_s = ...
fallback = unavailable | fixed_drop
```

投影应保存：policy/version、候选区间、最终 start/end、duration、occupancy threshold、fallback reason 和 availability。不能只覆盖 `steady_duration_ns` 而丢失判定依据。

这是指标和报告语义变更，按项目约束需要用户确认，并应提升 formula/projection contract version。

#### P1：精确 `/metrics` diagnostics

vLLM 在 trial 前后抓取 Prometheus counter 并做 delta，可得到 accepted draft tokens、draft tokens、per-position acceptance、diffusion denoising steps 等精确事实。建议实现为可选 diagnostics collector：

- composition 阶段选择 collector；
- trial 前后抓原始样本，校验 counter reset、label set 和 server restart；
- 保存 endpoint、metric selector、raw before/after hash、delta、解析器版本和 unavailable reason；
- server-specific 名称映射放在 plugin，不进入通用 engine；
- 精确指标和 SSE/chunk 推断指标分开命名，不互相覆盖。

#### speculative 指标纠正结果

原实现用 completion token 与 ITL JSON event 数估算 `avg_decoded_tokens_per_iter`，再推导 `approx_spec_acceptance_rate`。这只能称为 event/chunk 粒度近似，不能证明 draft token 接受率。

本轮已完成：

1. 保留 request/attempt/ITL 事实；
2. formula version 提升为 v2，现有 speculative 字段在无服务端事实时为 unavailable；
3. `reproject` 可从同一事实生成 v2 metric points，并保留 v1 点；
4. 文档和报告缺失时展示 `-`，不填 0。

服务端 exact diagnostic metric 仍是 P1，后续应使用 trial 前后 `/metrics` counter delta 独立实现。

#### token/event/chunk 边界

vLLM、EvalScope 和 AISBench 都容易把 SSE event 当 token 时间点。当前项目也应把协议观测事实明确命名为 event/chunk offset；只有在协议保证一个 event 对应一个 token 时，才能投影为 token ITL。若一个 event 带多个 token，应将 ITL 标为不可用或采用有公式版本的估计，不能伪装成精确 token 间隔。

### 5.6 持久化、重投影与报告

#### 当前优势

当前 schema v5 保存规范化事实表：

- `runs`；
- `trials`；
- `logical_requests`；
- `request_results`；
- `arrival_facts`；
- `session_results`；
- `metric_samples`；
- `metric_points`；
- `result_outbox`；
- `post_process_executions`。

结果写入使用有界队列和批量事务；报告以只读 SQLite 和 `fetchmany` 访问。这是对比工具最难替代的优势。vLLM 默认只留扁平 JSON，EvalScope 的 SQLite 缺错误/status/trace/公式/指纹且会存 pickle+base64 正文，AISBench 的 SQLite 主要是 NumPy BLOB 附件库。

关键源码：

- `perf_benchmark/results/schema.py:41-183`
- `perf_benchmark/results/ingestion.py:41-64,170-270`
- `perf_benchmark/results/reports.py:152-181,290-300`

#### P0：正式 re-projection

当前已有事实和 formula version，却没有 `perf-benchmark reproject` 这样的正式入口。建议：

```text
perf-benchmark reproject \
  --db results/run.db \
  --run-id RUN_ID \
  --formula-version v_next \
  --window-policy occupancy_v1 \
  --dry-run
```

行为要求：

- 只读原始 request/session/arrival facts；
- 新版本 metric points 与旧版本并存，或在明确事务和备份策略下替换；
- 记录 projection contract、formula、window policy、代码版本、执行时间和 diagnostics；
- dry-run 展示将新增/替换的点和不可重算字段；
- 不修改 prepared DB、selection 或 request facts；
- 导出时允许选择 projection version。

#### schema v5 的兼容边界

`initialize_schema()` 只接受空库或与 canonical v5 完全一致的数据库，明确报错“historical schema upgrades are unsupported”。这对当前开发阶段安全，但不能直接复用旧结构结果库。未来仍需决定：

- schema migration 是 in-place、copy-on-write 还是只读旧版 adapter；
- 旧公式能否在旧 schema 上重投影；
- 新字段缺失时如何表达 unavailable；
- 迁移如何备份、校验 row count/hash，并可恢复。

修改 SQLite schema、公式版本、持久化字段和报告列语义都属于需确认范围。

#### P1：有界时序可视化

当前 HTML 主要是摘要卡片、表格和直方图，缺少 request timeline、planned/offered/admitted/completed RPS、并发占用、scheduler lag、permit starvation、TTFT/TPOT 随时间变化。

不能照搬 EvalScope/AISBench 将每个 completion point 全部塞入 JSON/浏览器。建议在 SQL/报告投影层按目标像素数做固定内存聚合：

- 时间桶 min/max/mean/count；
- LTTB 或等价有界下采样；
- 错误/重试/拒绝单独计数；
- 极端点保留 top-K；
- 图表 artifact 记录 query/window/downsample version；
- 大 run 的 HTML 体积和报告进程 RSS 有门禁测试。

预期效果：能直接判断压测端是否追不上、服务何时饱和、稳态是否成立、错误是否集中出现，同时保持大数据报告内存有界。

#### 隐私与正确性评估的取舍

当前项目不默认持久化 prompt/响应正文，这是相对 EvalScope/AISBench 的安全优势，但也意味着无法直接做 exact-match、judge、pass@k 或离线内容审计。若产品要扩展正确性评估，需先确认安全策略：

- 默认只存 hash、长度、结构化 usage 和质量标签；
- 可选脱敏正文必须独立加密/访问控制，不能混入普通 result DB；
- judge 插件只接收显式授权字段；
- manifest 记录 redaction/judge/model/version；
- 日志永不打印正文和密钥。

### 5.7 sweep、容量搜索与专项工具

#### 当前能力

当前项目已有 fixed 和 adaptive sweep、capacity criteria、warmup/selection allocation、trial fact store 和统一质量判定。它比 vLLM 的 subprocess + JSON/CSV 拼接更有审计基础。

#### P0：repetitions 与抗噪聚合（已完成）

fixed/adaptive sweep 已支持默认 3 次的 `repetitions`、`min_valid_repetitions`，以及
`same_selection`/`disjoint_selection` 输入分配。point ID 和 repetition index 写入冻结的 Trial
projection policy；点级事实使用 `scope=sweep-point`、`formula_version=repetition-v2`，并在 schema v5
保存 availability、reason 与 valid/expected/missing counts。

主值为 median，并保存 mean、MAD、CV、min/max、双侧 10% trimmed mean；至少 5 个有效 repetition
时以 point/metric identity 固定随机源，生成 deterministic bootstrap median 2.5%/97.5% CI。
失败或不满足 capacity/sweep qualification 的 repetition 不进入性能聚合，同时保存 expected、
valid、failed 和 point qualification。adaptive search 收齐该点 repetitions 后，用有效值 median
推进容量判定；不足 `min_valid_repetitions` 的 Trial 事实仍保留，但不能成为有效容量点。

`run --resume-run-id` 只接受 effective config、prepared snapshot、dataset/selection identity、
component graph 和 trial plugins 一致的 Run；跳过 completed repetition，从持久化 metric points
回放 adaptive observation，拒绝覆盖同名 incomplete Trial。尚未实现 cache reset hook 和 Pareto 投影。

#### Pareto 与服务参数 sweep

vLLM 支持服务参数、benchmark 参数 Cartesian product、link variables、resume、cache reset 和 tokens/s/user、tokens/s/GPU Pareto。当前项目可以基于现有 trial facts 增加 Pareto 投影，但“自动启动/停止服务并改服务参数”会扩大到外部系统控制，应作为独立 orchestration/plugin 能力并显式授权，不应让通用 `run` 默认管理服务进程。

#### vLLM 专项 probe

startup、compilation、MM processor、encoder forward 等高度依赖 vLLM 内部 API。若产品目标包含引擎研发，应单独提供 `probe vllm-startup`、`probe vllm-mm-processor` 或插件包；其结果可以写同一 run/trial/metric fact store，但执行器不能污染通用 HTTP `LoadEngine`。

## 6. 当前项目自身问题与修复状态

### 6.1 `discover-comparisons` 命令：已修复

已新增 canonical SQLite comparison discovery：按 backend/model/gpu/reader/adapter 对齐最新 completed run，
生成当前 `export --run-ids ... --focus-run-id ...` 可执行 plan，并有 parser/invocation 回归测试。

### 6.2 speculative acceptance 口径：已修复

formula v2 不再从 completion token/ITL event 数推断 speculative acceptance；没有服务端 counter 时字段为
unavailable。prefill/decode/output 指标完整保留，旧 formula metric points 可通过版本继续审计。

### 6.3 MySQL run projection 旧配置字段：已修复

run projection 现在输出 canonical reader/adapter/builder kind，并兼容旧 string binding 与
`dataset.format`；回归测试覆盖 canonical 和 legacy 配置。

### 6.4 schema/重投影策略：已收口

ADR-0003 已将 schema evolution、formula evolution、projection execution 分开：v5 非空未知库 fail-fast，
未来结构迁移必须 copy-on-write；`reproject` 只处理 contract v2 completed Trial，旧/新 formula points 并存。

### 6.5 `TrialProjection` 双调用形状和反向 facade：已收口

`project()` 现在只接受 `TrialProjectionRequest`，policy 唯一来自 Trial 开始时冻结的 JSON；
`results.reporting.run_with_console` 已删除，AST import boundary 禁止 results 重新依赖 CLI。

### 6.6 代码量门禁：已通过深模块收缩修复

按 `tests/test_code_size_gates.py` 的 AST 口径，当前余量为：

| 范围 | 当前 | 上限 | 余量 |
|---|---:|---:|---:|
| production 全包 | 11,560 | 11,560 | 0 |
| 非 CLI command production | 10,573 | 10,605 | 32 |
| CLI command adapters | 987 | 1,005 | 18 |
| core + engine + application | 4,566 | 4,590 | 24 |
| datasets | 2,571 | 2,600 | 29 |
| protocols | 665 | 700 | 35 |
| results | 1,534 | 1,600 | 66 |

独立总门禁仍为 11,560，没有增加；分桶门禁只是附加约束，不能替代总门禁。export/generation-profile 命令 adapter 已从 results/application 移到
`cli/commands`，model preflight 归入 application 准备阶段；无调用的 protocol decorator、middleware
转发函数和 subscriber 浅模块被删除。results/protocols 的真实余量分别提升到 66/35，P0/P1 可以
在清晰 seam 中继续演进，但仍不能保留重复旧路径。

### 6.7 插件装载：条件性扩展，不是当前缺陷

当前 `PluginRegistry` 支持注册、resolve 和 freeze，且蓝图明确要求没有真实包外需求时不启用动态发现。
因此本轮不引入会扩大代码装载面的 entry point。若未来私有协议/数据集成为独立包，可在 P2 增加：

- 配置中的显式 allowlist；
- 只在 composition 前加载；
- 校验 category/name/version/capability 冲突；
- manifest 记录 distribution、version、entry point 和代码/包指纹；
- 装载失败 fail-fast；
- trial/runtime 禁止动态替换插件。

不应复制 AISBench registry 默认覆盖同名实现、加载异常吞掉的行为。

## 7. 建议修改清单

### 7.1 P0-A：确定性缺陷已完成

| 修改 | 为什么 | 主要模块 | 测试 | 预期效果 |
|---|---|---|---|---|
| 修复 `discover-comparisons` 导入 | 当前命令必坏 | `cli/commands/`、canonical application service | CLI invocation、架构导入测试 | 恢复已暴露命令 |
| 修复 MySQL reader 字段 | 远端摘要可能为空 | `results/run_projection.py` | projection/payload contract | 本地/远端元数据一致 |
| 纠正 speculative 语义 | 文档与实现冲突，近似被误当 exact | `results/projection.py`、formulas、metrics docs/report | 公式版本、exact/approx/unavailable | 指标可信且可与服务端 counter 对照 |

### 7.2 P0-B：生产 trace + Responses（核心完成）

主要修改：

- `config/`：新增 trace schema/redaction/body/header allowlist 和 Responses protocol 严格模型；
- `core/`：新增小型 request envelope/route value object，避免把协议 JSON 泄漏到 engine；
- `datasets/io|recipes|pipeline/`：流式 trace reader、prepared builder 字段、指纹；
- `protocols/`：Responses client/target/event parser；
- `application/`：composition 绑定，不新增运行时动态插件；
- `results/`：只保存 route/request identity/hash 和必要结构化事实，不默认保存正文。

已有测试覆盖 lazy/oversize-before-JSON、Reader 强制绑定、batch/feed 既有边界、header redaction
与 target precedence、prepared cache identity、Responses SSE、model/request ID/timestamp/body override，
以及 prompt/header/API key/HMAC key 不进入 result DB 或日志。百万级 trace 的独立 RSS staircase、
Parquet 和 LoRA route 仍属于扩展验收。

效果：可以忠实复现生产请求结构和到达节奏，同时不牺牲有界内存、隐私和可追溯性。

### 7.3 P0-C：repetitions + occupancy steady + session projection + reproject（核心完成）

主要修改：

- trial planner 增加 point/repetition 概念；
- selection allocation 支持 same/disjoint repetition policy；
- result projection 新增 versioned window policy 和 session metrics；
- CLI 新增 `reproject`；
- report/export 允许选择 projection/formula version；
- point/repetition 先存入 versioned projection policy，未改 schema。

测试：

- 人工 ramp-up/plateau/ramp-down 事件流的稳态窗口 golden test；
- 无稳态、短稳态、counter gap、失败风暴；
- 多轮首轮/后续轮、提前失败、缓存 eligible 分母；
- 同 facts 不同 formula version 的并存与重算；
- repetition 缺失/失败/resume/manifest mismatch；
- 聚合对单个异常点的鲁棒性。

效果：容量结论从“单次跑出来的数”升级为抗噪、可解释、可重算的统计结论。

### 7.4 P1：ramp、服务端 diagnostics、时序图、路由

这些能力都可以沿现有 seam 集成：

- ramp 是 arrival process decorator；
- `/metrics` 是 trial lifecycle diagnostics plugin；
- timeline 是只读 fact projection + bounded downsampling；
- multi-model/LoRA 是 selection-time assignment；
- tokenizer probe 是 preflight observer。

它们都不需要新增第二套 engine、绕过 prepared 数据或在 runtime 动态替换插件。

### 7.5 P2：条件性建设

- 分布式：先用 client overhead/lag 证据建立准入门槛；
- vLLM startup/MM：独立 probe/plugin；
- 第三方插件：composition 前 allowlist 加载；
- 正确性评估：先确认正文、脱敏、judge 和存储安全边界；
- Helm Job/声明式 case 编排：若要产品化批量运行，再统一 CLI/TOML/Helm case contract；当前 toolbox 式部署不应直接演变成隐式外部编排。

## 8. 明确不建议复制的实现

1. 不复制 vLLM、EvalScope、AISBench 的全量 request/conversation/trace list。
2. 不为全部请求一次性创建 asyncio task 后统一 `gather`。
3. 不把 semaphore 前 backlog 隐藏起来且不计 admission wait。
4. 不用 pandas、`json.load`、`readlines()`、HF Dataset 或共享内存整批数据替代 prepared pipeline。
5. 不预生成完整 delay/rate schedule；arrival 必须是有界、seedable iterator。
6. 不默认持久化 prompt、响应正文、raw response、traceback、API key 或 cookie。
7. 不使用 pickle+base64 作为长期结果事实格式。
8. 不把缺失指标填 0；必须是 `unavailable` 加原因。
9. 不把 SSE event/chunk 无条件当 token。
10. 不在 tokenizer 对齐失败后静默继续；只能 strict fail 或显式 warn。
11. 不用同名插件静默覆盖或吞掉装载异常。
12. 不让 sweep 自动换一组不透明 prompt，却仍把各点当严格可比。
13. 不把多进程误称为分布式，也不在没有客户端瓶颈证据时提前建设复杂协调器。
14. 不把 vLLM 内部 startup/MM processor 逻辑塞进通用 HTTP runtime。

## 9. 分阶段路线图

### 阶段 0：修复事实错误和架构收口

- 修复三个确定性缺陷；
- 收口 `TrialProjection` canonical 调用形状；
- 定义 schema/formula/projection 兼容策略；
- 为 P0 新模块腾出代码量门禁余量。

验收：相关 CLI/投影/远端 payload 回归测试通过；旧指标仍可识别；无现有用户改动被覆盖。

### 阶段 1：生产 trace 与 Responses（有界 JSONL 核心完成）

- 流式 trace envelope；
- redaction/allowlist/byte budget；
- per-request model/ID/body/timestamp，header 名称/HMAC 与 target middleware；
- Responses protocol；
- selection/manifest 指纹。

验收现状：lazy/bounded reader、prepared hash、正文/密钥不进入日志和 result DB、按 timestamp/model
重放已有自动化证据；百万级 RSS、Parquet、动态逐请求 header 和 LoRA route 尚未验收。

### 阶段 2：可信容量结论（核心完成）

- repetitions/resume/稳健聚合；
- occupancy steady v1；
- session/trace metrics；
- reproject CLI；
- formula/projection version 选择。

验收：同一 facts 可生成多个可区分的 projection；容量搜索按 repetition median 判定并对单次异常
不敏感；resume 有应用级中断恢复证据；稳态区间和 fallback 可解释；session cache 分母可审计。

### 阶段 3：诊断和可视化（客户端饱和诊断完成，其余待补）

- ramp；
- exact server metrics；
- bounded timeline/concurrency/RPS；
- multi-model/LoRA；
- tokenizer conformance。

已完成的客户端诊断包括 FD、connector/socket、connection acquisition wait、feed starvation、
CPU/RSS、event-loop/dispatch lag 和 result queue；真实模型服务上的单机容量标定仍需授权 E2E。

验收：planned/offered/admitted/completed 四条时间线可对照；大报告内存/HTML 体积有门禁；exact 与 approximate 指标不会混淆；路由可按 seed 重放。

### 阶段 4：按证据扩展边界

- 客户端确实饱和时建设分布式；
- 有引擎研发需求时建设 vLLM-specific probe；
- 有私有扩展需求时建设 allowlisted entry-point loading；
- 有正确性需求时建设安全隔离的 quality/judge pipeline。

## 10. 完成标准

每项新增能力都应回答以下问题：

1. 配置是否由 Strict Pydantic 在 prepare/run 前校验？
2. reader、schedule、runtime task、结果 ingestion 和报告在大数据下是否有界？
3. cache key/manifest 是否包含 source、schema、redaction、tokenizer、seed、算法和插件版本？
4. 运行期是否只读已冻结的 prepared/selection，路由是否可重放？
5. request/session/attempt/arrival/diagnostic 原始事实是否完整，派生指标是否有公式和窗口版本？
6. 缺失指标是否表达为 unavailable 而不是 0？
7. CLI、TOML、Docker、Helm 和文档示例是否使用同一语义？
8. 是否有内存、复现、协议 fixture、投影 golden、报告 RSS 和架构边界测试？
9. 是否没有记录 prompt、响应正文、API key、cookie、私有 tokenizer 内容？
10. 是否保持唯一 `LoadEngine`，没有新增旁路 scheduler 或运行时动态插件？

## 11. 实施前需要确认的事项

以下事项超出默认修改授权，不能在后续实现中直接假定：

| 事项 | 需要确认的决定 | 原因 |
|---|---|---|
| SQLite schema | 是否新增 point/repetition/window/route/diagnostic 规范化字段，以及 migration 方式 | 会改变结果 schema、持久化字段和历史数据库兼容性 |
| 指标和公式 | speculative exact/approx 命名、occupancy window、TTFAT/eligible cache 定义、formula version | 会改变指标口径和报告列语义 |
| 响应/正确性事实 | 是否允许保存脱敏正文、hash、质量标签或独立加密 artifact | 涉及隐私、安全和结果库边界 |
| 默认配置 | ramp、retry、trace header/body、tokenizer probe 的默认开关和失败策略 | 改变默认值需要兼容决策 |
| 第三方插件 | allowlist 来源、包指纹、是否允许外部 entry point | 可能扩大代码装载和远端访问范围 |
| 外部服务控制 | sweep 是否可启动/停止模型服务、执行 cache reset hook | 会产生超出普通压测的外部状态变更 |
| E2E | Docker、真实模型、网络、MySQL、Prometheus `/metrics` 验证范围 | 需要真实外部资源和明确授权 |
| 发布制品 | 是否同步 Docker 基础镜像、Helm 默认资源、repository tokenizer/dataset 清单 | 涉及发布产物布局和默认资源 |

本轮实现修改了 canonical code、测试、配置 schema、结果 SQLite schema v5 和用户文档；
Docker/Helm 同步增加了 Runtime Artifact Cache 持久目录，但未修改依赖、内置资源清单或用户数据。

## 12. 源码证据索引

### 12.1 perf-benchmark-refactored

- 严格配置与协议模型：`perf_benchmark/config/models.py:42-44,78-136,259-309,410-423,430-739,829-907`
- protocol registry：`perf_benchmark/protocols/plugins.py:45-82`
- 流式 reader：`perf_benchmark/datasets/io/readers.py:26-287`
- prepared/cache/原子发布：`perf_benchmark/datasets/pipeline/__init__.py:84-121,143-180,195-281,328-353`
- selection 冻结：`perf_benchmark/datasets/pipeline/selection_artifacts.py:11-48`
- 有界只读 feed：`perf_benchmark/datasets/pipeline/feed.py:32-219`
- run manifest：`perf_benchmark/application/__init__.py:193-244`
- 统一调度与 arrival facts：`perf_benchmark/engine/load_engine.py:161-295,341-460`
- 结果 schema：`perf_benchmark/results/schema.py:41-183,211-230`
- 公式和投影：`perf_benchmark/results/formulas.py:7-90`、`perf_benchmark/results/projection.py:88-225`
- ingestion：`perf_benchmark/results/ingestion.py:41-64,170-270`
- 报告流式查询：`perf_benchmark/results/reports.py:152-181,290-300`
- HTML 当前图表边界：`perf_benchmark/results/reporting/html.py:16-80,192-202`
- sweep 单点 trial：`perf_benchmark/application/trial_assembly.py:244-274`
- 插件冻结：`perf_benchmark/core/plugins.py:77-137`、`perf_benchmark/application/components.py:176`
- 代码量门禁：`tests/test_code_size_gates.py`

### 12.2 vLLM

- benchmark 家族：`/Users/zcw/Downloads/vllm-main/vllm/entrypoints/cli/benchmark/main.py:18-26`
- 全量 dataset/list contract：`/Users/zcw/Downloads/vllm-main/vllm/benchmarks/datasets/datasets.py:262-285,2094-2486`
- 全量 task/gather：`/Users/zcw/Downloads/vllm-main/vllm/benchmarks/serve.py:974-1043`
- Gamma/Poisson/绝对时间调度：`.../benchmarks/serve.py:393-504`
- linear/exponential ramp：`.../benchmarks/serve.py:368-390,1905-1923`
- timed trace：`.../benchmarks/datasets/datasets.py:1437-1598`
- per-request override：`.../benchmarks/datasets/datasets.py:76-96`、`.../benchmarks/serve.py:1004-1035`
- exact speculative/diffusion metrics：`.../benchmarks/serve.py:179-312,1050-1118`
- sweep/repetition/resume/Pareto：`.../benchmarks/sweep/param_sweep.py:7-155`、`server.py:14-142`、`serve.py:214-508`、`plot_pareto.py:54-155`
- throughput/latency/startup/MM processor：`.../benchmarks/throughput.py:50-517`、`latency.py:80-172`、`startup.py:108-306`、`mm_processor.py:46-370`

### 12.3 EvalScope Perf

- Responses API：`/Users/zcw/Downloads/evalscope/evalscope/perf/plugin/api/openai_responses_api.py:22-215`
- workload trace schema：`.../perf/plugin/datasets/workload_trace.py:74-129`
- body/timestamp/header/request ID/model：`.../workload_trace.py:141-165,182-221,261-285`
- header sanitization：`.../perf/plugin/api/base.py:9-52`
- trace/session metrics：`.../perf/utils/trace_metrics.py:19-35,73-118,165-220`
- SLA 自动搜索：`.../perf/sla/sla_run.py:119-240`
- 全量单轮/多轮/trace：`.../perf/benchmark.py:62`、`.../perf/multi_turn_benchmark.py:83`、`.../workload_trace.py:141-221`
- open-loop 无界 task：`.../perf/core/strategies/open_loop.py:91-195`
- DB schema/pickle 正文：`.../perf/utils/db_util.py:46-114`
- 百分位全量加载：`.../perf/utils/db_util.py:165-257`
- timeline/trace accumulator：`.../perf/utils/workload_timeline.py:106-121,231-240`、`.../perf/utils/trace_metrics.py:126-180`

### 12.4 AISBench

- registry/entry point：`/Users/zcw/Downloads/benchmark/ais_bench/benchmark/registry.py:21-84`
- Custom/ShareGPT/Synthetic/Mooncake：`.../datasets/custom.py:98-130`、`sharegpt.py:19-63`、`synthetic.py:71-188,248-346`、`mooncake_trace.py:30-70,125-238`
- 多进程/共享内存：`.../tasks/openicl_api_infer.py:133-230,323-397`
- Gamma/ramp/timestamp：`.../tasks/utils.py:456-538`
- pressure：`.../openicl/icl_inferencer/icl_base_api_inferencer.py:427-465`
- 多轮 history policy：`.../openicl/icl_inferencer/icl_multiturn_inferencer.py:65-196`
- TGI/Triton/MindIE：`.../models/api_models/tgi_api.py:69-92`、`triton_api.py:73-98`、`mindie_stream_api.py:68-85`
- 稳态 detector：`.../calculators/stable_perf_metric_calculator.py:62-182`
- JSONL + NumPy SQLite：`.../openicl/icl_inferencer/output_handler/base_handler.py:137-181`、`.../output_handler/db_utils.py:10-70`
- timeline HTML：`.../summarizers/default_perf.py:434-467`

## 13. 最终判断

`perf-benchmark-refactored` 不需要变成 vLLM、EvalScope 或 AISBench 的复制品。它的正确方向是：继续做四者中“事实最完整、数据最有界、运行最可复现”的框架，再选择性吸收竞品的生产 trace、Responses、ramp、稳态识别、重复试验、精确服务端诊断和时序可视化。

如果按本报告的优先级实施，预期结果是：

- 功能面达到或超过通用在线 benchmark 的主流能力；
- 长时间/大规模 trace 仍保持有界内存；
- 容量、稳态、session 和 speculative 结论可以追溯到原始事实与公式版本；
- 相同输入、配置、seed 和依赖可以重放同一 selection、路由和到达过程；
- 新协议、私有数据集和引擎诊断可以沿现有 seam 集成，而不会产生第二套调度器或破坏 prepared 生命周期。
