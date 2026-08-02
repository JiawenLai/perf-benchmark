# perf-benchmark 与 vLLM、EvalScope Perf、AISBench 差距分析

> 调研日期：2026-08-02
>
> 当前项目基线：`aa71b09adced812c82beeddfe3e60e8f301d509f` 加当前工作区实际改动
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
4. embedding、rerank、audio、multimodal、OpenAI chat/completions、MindIE/KTS/Mistral 方言已经存在；多 SLO goodput、cached/new prompt throughput、overall/last-30s/drop-first-20% 窗口和近似投机解码指标也已经存在，不能再把它们列为“待补能力”。
5. 结果库保存 run、trial、logical request、attempt、arrival、session、metric point、diagnostics、outbox 等事实，报告可以从事实重新计算，而不是只有一次性摘要。

真正应优先补齐的能力如下。

| 优先级 | 能力 | 主要参照 | 结论 |
|---|---|---|---|
| P0 | 有界的生产 trace 全量回放：每请求 body/header/model/request ID/timestamp | EvalScope | 当前历史回放只覆盖调度语义，无法忠实回放生产请求差异；这是最重要的功能缺口 |
| P0 | OpenAI Responses API | EvalScope | 协议覆盖中的明确空白，适合在现有 protocol seam 中新增，不需要改调度内核 |
| P0 | sweep/adaptive 每点重复试验与抗噪聚合 | vLLM、EvalScope SLA | 当前每个点只运行一次，容量边界容易被抖动、冷缓存和偶发失败影响 |
| P0 | 基于占用率的版本化稳态窗口 | AISBench | 当前“丢弃前 20%”是固定规则，不等于服务进入稳态 |
| P0 | session/trace 指标：首轮 TTFT、TTFAT、cache hit、eligible cache hit | EvalScope | 当前 session 投影主要是时长、数量和成功率，尚未发挥既有 session/turn 事实价值 |
| P0 | facts re-projection / `reproject` CLI | 当前结果架构自身 | 已有原始事实和公式版本，但缺少正式的重算入口和 schema/公式兼容策略 |
| P1 | linear/exponential ramp | vLLM、AISBench | 应扩展 arrival process，逐次生成且 seedable，不预生成 O(N) schedule |
| P1 | trial 前后 `/metrics` 精确诊断 | vLLM | 用服务端 counter 替代 chunk 推断，先支持 speculative/diffusion，再抽象通用采集器 |
| P1 | 有界 timeline/concurrency/RPS 可视化 | EvalScope、AISBench、vLLM | 当前 HTML 偏聚合卡片和直方图，缺少定位排队、升压、抖动和稳态的时序证据 |
| P1 | 多模型/LoRA 路由 | vLLM | 将每请求路由固定到 selection manifest，可做轮询、加权和 seed 随机 |
| P1/P2 | 服务 tokenizer 一致性探针 | vLLM | 可选 strict/warn，比对本地 token count 与 `/tokenize`/usage，记录 hash 和能力，不记录正文 |
| P2 | 分布式 load generator | 无成熟直接参照 | 只应在客户端开销证据证明单进程无法打满服务后建设 |
| P2 | vLLM startup/MM processor 专项 probe | vLLM | 应是独立 engine-specific probe，不应塞入通用 HTTP runtime |
| P2 | 显式第三方插件装载 | AISBench | 仅 composition 前按 allowlist 装载并记录包版本/指纹，运行期仍冻结 |

另外，当前工作区已经发现三个不依赖竞品比较、应先修复的确定性问题：

1. `discover-comparisons` 注册后导入不存在的 `perf_benchmark.application.orchestration`，命令会直接失败。
2. 文档声称 speculative acceptance 来自协议原始 accepted/rejected/draft 字段，但投影实际按 completion token 和 ITL event 数推导，口径与文档不一致，且不能代表精确服务端接受率。
3. MySQL run projection 读取旧字段 `dataset.format`，当前配置已经是 `dataset.reader`，远端摘要字段可能为空。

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

当前项目的非 E2E 验证结果为 `732 passed, 2 skipped`；`uv lock --check`、Ruff、AST/编译检查和 `git diff --check` 均通过。未执行需要 Docker、Ollama、真实模型、网络或 MySQL 的 E2E。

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
| 每请求完整 body/header/model/ID 回放 | 无 | body override 有，trace 字段有限 | 强 | 有限 |
| 多轮/session 调度 | 强 | Python `serve` 无 | 有，但仅闭环且全量 conversation | 有，多种 history policy |
| think time/会话率/会话并发 | 强 | 无 | 有限 | 会话率与逐轮 HTTP rate 语义混合 |
| embedding/rerank/audio | 已有 | 已有 | embedding/rerank 已有 | 依协议/任务而定 |
| OpenAI Responses | 无 | 无 | 有 | 无明确实现 |
| 多模型/LoRA 请求路由 | 无系统化能力 | 强 | trace model map | 有限 |
| retry/backoff | session turn 有；独立请求缺 | 无 | 正式请求无 | API 基类有 retry |
| 多 SLO goodput/quality gate | 强 | 强 | SLA 搜索强 | 性能阈值与评测能力广 |
| cached/new prompt 指标 | 强 | prefix/cache 场景强 | cache 指标强 | 有限 |
| first-turn TTFT/TTFAT/eligible cache hit | 无投影 | 无 session | 强 | 无同等体系 |
| overall/last-30s/drop-first-20% | 已有 | Python 主路径无同等版本化窗口 | 已有 | 无同名窗口 |
| 占用率稳态识别 | 无 | 本地 Rust 源有，当前 Python 回退无 | 无 | 有 |
| 精确 speculative/diffusion counter | 无，当前为近似 | 强，抓 `/metrics` 前后差值 | 近似 | 无 |
| normalized result fact store | 强 | 无，扁平 JSON | 中，SQLite 字段不完整 | 弱，JSONL + NumPy BLOB SQLite |
| formula/schema version | 强，但迁移策略缺 | 无 | 无 | 无 |
| facts re-projection CLI | 无 | 无 | 无 | 无 |
| timeline/concurrency/RPS 图 | 不足 | timeline 有 | 强 | 强 |
| fixed/adaptive sweep | 强 | workload/服务联合 sweep 更丰富 | rate/parallel sweep + SLA | pressure/配置组合 |
| 每点 repetitions/聚合/resume/Pareto | 无完整支持 | 强 | SLA 多次平均，展示较强 | 有限 |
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

#### 当前待补

当前历史回放模型能表达到达时间，但 canonical request 只保留统一请求字段，adapter 会丢弃生产 trace 中的任意 body、header、per-request model 和原始 request ID。全局 `extra_body` 不能替代每请求 override。

建议新增一个 `PreparedRequestEnvelope` 或等价深模块，明确区分：

- 可执行字段：task kind、normalized content、output constraint、timestamp；
- 路由字段：model/adapter/tenant/request ID；
- 受控 override：允许的 body key 和 header key；
- 敏感字段：在 prepare 时按 redaction policy 删除、哈希或拒绝；
- 审计字段：source row ID、trace digest、redaction policy version、schema version。

大 body 不能直接无限制塞入内存或结果事实；prepared builder 和 runtime feed 都应继续受单记录 byte 上限、batch byte 上限和 in-flight byte 上限约束。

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

#### 不应立即做分布式

三类对比工具的服务压测主路径都没有成熟的多机全局到达协调。AISBench 是本机 multiprocessing，不等于分布式。当前项目已有 client-overhead 测试和调度 lag/unmet permit 事实，应先建立“客户端是否成为瓶颈”的证据：CPU、event-loop lag、socket wait、feed starvation、admission lag、单机最大稳定 RPS。只有确认单机无法打满目标服务后，再设计跨节点时钟、request ID 分片、全局 rate、事实归并和去重。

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

#### P0：生产 trace envelope

EvalScope 的 workload trace 能保留每请求 body、header、request ID、timestamp 和 model，这是当前最值得吸收的能力。但必须改造成有界、脱敏、可指纹的实现：

- reader 流式读取 JSONL/Parquet；
- recipe 将 trace schema 映射到受控 envelope；
- header 默认拒绝 authorization、cookie、hop-by-hop 和项目配置的敏感键；
- CLI/global header 的优先级明确，建议安全配置覆盖 trace；
- body 仅允许 allowlist 或显式 `unsafe_allow_unknown_body_fields`；
- 原始 body/header 不进入普通日志和 request result；
- prepared manifest 记录 schema、source digest、redaction policy 和字段映射 hash；
- 每请求 model/LoRA/router assignment 固化进 selection，保证相同输入和 seed 可重放。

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

#### 当前 speculative 指标必须纠正

`results/projection.py` 当前用 completion token 与 ITL JSON event 数估算 `avg_decoded_tokens_per_iter`，再推导 `approx_spec_acceptance_rate`。这只能称为 event/chunk 粒度近似，不能证明 draft token 接受率。与此同时，当前指标文档又声称 speculative acceptance 只来自协议原始 accepted/rejected/draft 字段，二者矛盾。

推荐方案：

1. 保留原始 request/event 事实；
2. 将现有字段明确改名为 `event_derived_*` 或标记 deprecated/unavailable；
3. 新增服务端 exact diagnostic metric；
4. 提升 formula version，并通过 `reproject` 生成新版本 metric points；
5. 报告明确展示 `exact`、`approximate`、`unavailable`，禁止缺失时填 0。

这会改变指标/报告列语义，必须先确认。

#### token/event/chunk 边界

vLLM、EvalScope 和 AISBench 都容易把 SSE event 当 token 时间点。当前项目也应把协议观测事实明确命名为 event/chunk offset；只有在协议保证一个 event 对应一个 token 时，才能投影为 token ITL。若一个 event 带多个 token，应将 ITL 标为不可用或采用有公式版本的估计，不能伪装成精确 token 间隔。

### 5.6 持久化、重投影与报告

#### 当前优势

当前 schema v4 保存规范化事实表：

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

#### schema v4 的内部不足

`initialize_schema()` 只接受空库或与 canonical v4 完全一致的数据库，明确报错“historical schema upgrades are unsupported”。这对当前开发阶段简单，但不能支撑长期结果复用。需要先决定：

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

#### P0：repetitions 与抗噪聚合

当前 planner 对每个 concurrency/length 组合创建一个 trial，没有每点重复次数和点级聚合。建议在 trial 之上增加 `sweep_point_id` 和 repetition：

- `repetitions`、`min_valid_repetitions`；
- 输入策略显式选择 `same_selection` 或 `disjoint_selection`，默认同 selection 以提高横向可比性；
- repetition seed 从 run seed、point ID、repetition index 稳定派生；
- 聚合提供 median、trimmed mean、MAD/CV、置信区间和失败比例；
- adaptive search 用稳健聚合值判定 guard/capacity，不用单次值；
- 支持 resume，避免重跑已经完整且 manifest 一致的 repetition；
- 必要时提供 cache reset hook，但 hook 是 composition-time 插件并记录执行事实。

预期效果：容量点和 Pareto 边界对偶发抖动更不敏感，重复运行也能解释差异来自输入、缓存还是服务状态。

如果需要 schema 新增 `sweep_point_id/repetition_index`，需先确认；也可以先把二者放入 trial workload/manifest，待 schema migration 策略确定后再规范化。

#### Pareto 与服务参数 sweep

vLLM 支持服务参数、benchmark 参数 Cartesian product、link variables、resume、cache reset 和 tokens/s/user、tokens/s/GPU Pareto。当前项目可以基于现有 trial facts 增加 Pareto 投影，但“自动启动/停止服务并改服务参数”会扩大到外部系统控制，应作为独立 orchestration/plugin 能力并显式授权，不应让通用 `run` 默认管理服务进程。

#### vLLM 专项 probe

startup、compilation、MM processor、encoder forward 等高度依赖 vLLM 内部 API。若产品目标包含引擎研发，应单独提供 `probe vllm-startup`、`probe vllm-mm-processor` 或插件包；其结果可以写同一 run/trial/metric fact store，但执行器不能污染通用 HTTP `LoadEngine`。

## 6. 当前项目自身不足与必须修复项

### 6.1 `discover-comparisons` 命令必坏

证据：`perf_benchmark/cli/commands/dataset_commands.py:72,113-114` 注册命令后，从已经不存在的 `perf_benchmark.application.orchestration` 导入 `discover_comparison_plan`。

建议修改：

- 找到当前 canonical comparison/discovery service 并改为依赖它；若能力已被重构删除，则在用户确认后移除命令和文档，而不是保留运行时 ImportError；
- 添加 CLI parser + invocation 回归测试；
- 添加架构测试禁止 canonical CLI 导入不存在/compat 模块。

效果：离线数据比较命令恢复可用，CLI help 不再暴露一个必然失败的入口。

### 6.2 speculative acceptance 口径与文档矛盾

证据：

- 近似计算：`perf_benchmark/results/projection.py:109,193-198`
- 文档声明：`docs/reports/metrics.md:53`

建议按 5.5 节处理：区分 event-derived approximate 与 server exact，提升 formula version，并通过 reproject 保留旧口径审计。不能简单删除已有 prefill/decode/output 内容来“消除问题”。

效果：报告不会把 chunk/event 推断误报为服务端 accepted draft token 事实，与 vLLM `/metrics` 结果可正确对比。

### 6.3 MySQL run projection 使用旧配置字段

证据：`perf_benchmark/results/run_projection.py:57` 读取 `dataset.format`，而当前 canonical 配置是 `dataset.reader`。

建议修改：

- 从严格配置快照中读取 `dataset.reader.kind` 或稳定的 reader binding；
- 对旧 run manifest 做兼容读取；
- 添加 run projection 单元测试和 remote payload contract 测试。

效果：远端摘要能稳定识别数据格式/reader，不再静默出现空字段。

### 6.4 schema/重投影策略尚未收口

当前 `CURRENT_SCHEMA_VERSION = 4`，只验证 canonical signature，没有迁移；`PROJECTION_CONTRACT_VERSION = 1`，但没有正式 reproject 命令和兼容矩阵。应把 schema evolution、formula evolution、projection execution 三者分开设计。

### 6.5 `TrialProjection` 双调用形状和反向 facade 未收口

`TrialProjection.project()` 同时接受新的 `TrialProjectionRequest` 和旧式 `trial_id + **legacy` 参数，并在内部构造 legacy policy。短期兼容有用，长期会扩大投影边界并让调用者绕过 trial 中冻结的 policy。

建议：

- canonical application 只传 `TrialProjectionRequest`；
- legacy facade 移到 `compat/` 或显式 adapter；
- 增加架构测试禁止新代码调用 legacy shape；
- 在兼容周期结束后由用户确认删除。

效果：投影接口变深，policy 来源唯一，便于实现 reproject 和版本校验。

### 6.6 代码量门禁只剩极小余量

按 `tests/test_code_size_gates.py` 的 AST 口径，当前余量为：

| 范围 | 当前 | 上限 | 余量 |
|---|---:|---:|---:|
| production 全包 | 11,521 | 11,530 | 9 |
| core + engine + application | 4,579 | 4,590 | 11 |
| datasets | 2,571 | 2,600 | 29 |
| protocols | 698 | 700 | 2 |
| results | 1,596 | 1,600 | 4 |

这意味着任何 P0/P1 功能都不能直接继续堆进 `protocols/`、`results/` 或 application 大模块。实施前应先做深模块收缩：把 Responses event contract、trace envelope、window policy、diagnostics collector、reprojection execution 各自形成小而清晰的模块，同时删除重复 facade/legacy shape。若门禁目标需要调整，也必须基于新模块边界，而不是简单提高数字掩盖膨胀。

### 6.7 插件装载仍是进程内静态注册

当前 `PluginRegistry` 支持注册、resolve 和 freeze，composition 后冻结是正确设计；但没有 entry-point 或显式第三方包装载。若未来私有协议/数据集增多，可在 P2 增加：

- 配置中的显式 allowlist；
- 只在 composition 前加载；
- 校验 category/name/version/capability 冲突；
- manifest 记录 distribution、version、entry point 和代码/包指纹；
- 装载失败 fail-fast；
- trial/runtime 禁止动态替换插件。

不应复制 AISBench registry 默认覆盖同名实现、加载异常吞掉的行为。

## 7. 建议修改清单

### 7.1 P0-A：先修确定性缺陷

| 修改 | 为什么 | 主要模块 | 测试 | 预期效果 |
|---|---|---|---|---|
| 修复 `discover-comparisons` 导入 | 当前命令必坏 | `cli/commands/`、canonical application service | CLI invocation、架构导入测试 | 恢复已暴露命令 |
| 修复 MySQL reader 字段 | 远端摘要可能为空 | `results/run_projection.py` | projection/payload contract | 本地/远端元数据一致 |
| 纠正 speculative 语义 | 文档与实现冲突，近似被误当 exact | `results/projection.py`、formulas、metrics docs/report | 公式版本、exact/approx/unavailable | 指标可信且可与服务端 counter 对照 |

### 7.2 P0-B：生产 trace + Responses

主要修改：

- `config/`：新增 trace schema/redaction/body/header allowlist 和 Responses protocol 严格模型；
- `core/`：新增小型 request envelope/route value object，避免把协议 JSON 泄漏到 engine；
- `datasets/io|recipes|pipeline/`：流式 trace reader、prepared builder 字段、指纹；
- `protocols/`：Responses client/target/event parser；
- `application/`：composition 绑定，不新增运行时动态插件；
- `results/`：只保存 route/request identity/hash 和必要结构化事实，不默认保存正文。

测试：

- 百万级 synthetic trace 的 RSS staircase；
- 单记录、batch、feed byte 上限；
- redaction/headers precedence；
- 同输入/seed/依赖产生相同 prepared/selection hash；
- Responses SSE fixture；
- trace model/LoRA/request ID/timestamp 重放；
- 密钥和正文不进入日志/DB。

效果：可以忠实复现生产请求结构和到达节奏，同时不牺牲有界内存、隐私和可追溯性。

### 7.3 P0-C：repetitions + occupancy steady + session projection + reproject

主要修改：

- trial planner 增加 point/repetition 概念；
- selection allocation 支持 same/disjoint repetition policy；
- result projection 新增 versioned window policy 和 session metrics；
- CLI 新增 `reproject`；
- report/export 允许选择 projection/formula version；
- schema 是否规范化 point/repetition/window execution 需先确认。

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

### 阶段 1：生产 trace 与 Responses

- 流式 trace envelope；
- redaction/allowlist/byte budget；
- per-request model/ID/header/body/timestamp；
- Responses protocol；
- selection/manifest 指纹。

验收：大 trace RSS 平坦；同输入/配置/seed 得到同 prepared 和 selection hash；正文/密钥不进入日志和 result DB；历史请求可按时间和路由重放。

### 阶段 2：可信容量结论

- repetitions/resume/稳健聚合；
- occupancy steady v1；
- session/trace metrics；
- reproject CLI；
- formula/projection version 选择。

验收：同一 facts 可生成多个可区分的 projection；容量搜索对单次异常不敏感；稳态区间和 fallback 可解释；session cache 分母可审计。

### 阶段 3：诊断和可视化

- ramp；
- exact server metrics；
- bounded timeline/concurrency/RPS；
- multi-model/LoRA；
- tokenizer conformance。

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

本报告本身只新增研究文档，没有修改代码、配置、schema、依赖、Docker、Helm 或用户数据。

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
