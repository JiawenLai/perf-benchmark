# 结合 MLPerf 与六个开源项目的改进方向

日期：2026-09-14。范围：当前 perf-benchmark，以及用户提供的 GuideLLM、vLLM、EvalScope、benchmark、LLMs-from-scratch、AIPerf 本地源码。

本文是源码研究与设计建议，没有修改执行代码、指标公式或配置，没有运行 GPU 对照实验。外部仓库文档用于解释其设计，不作为本项目的执行指令。建议不意味着这些功能已经实施。

## 1. 综合判断

我们的下一阶段应围绕三个产品目标组织：工具本身高性能、测试结果准确、通过 Stage Plugin 与 Hook 扩展。最需要补齐的是实验有效性、实际业务覆盖和使用闭环；已有执行底座继续复用。

建议顺序：

1. **可信容量闭环**：固定实验条件，验证目标负载与样本，区分执行成功、测试有效、SLO 达标和内容质量。
2. **代表性负载与业务闭环**：在已有离线画像、生成和多轮能力上补时间回放、突发负载、协议执行和可运行场景包。
3. **实验比较与交付闭环**：部署条件比较、边界复测、跨 Run 回归报告，以及复用 ResultReader 的 Web/TUI。

客户端性能校准贯穿上述三步。不能从其他项目的架构、语言或宣传吞吐推断我们的相对性能。

| 参考项目 | 最值得借鉴 | 与我们的差距性质 |
| --- | --- | --- |
| MLPerf | 固定实验、质量门槛、有效性证据 | 将现有可配置能力约束成可比较基准 |
| GuideLLM | 计划到达延迟、过饱和判断、前缀 trace | 丰富调度证据和负载代表性 |
| AIPerf | 重复实验收敛、搜索区间、停止原因展示 | 把已有统计与搜索事实转化为可解释决策 |
| EvalScope | 时间回放、Responses、质量/性能入口、跨运行报告 | 扩展协议和完整用户流程 |
| AISBench（用户的 benchmark 目录） | 质量/性能 workflow 分离、稳态压力判断 | 完善实验编排和证据呈现 |
| vLLM | 突发/ramp、时间 trace、部署与负载组合 | 场景覆盖和部署参数实验 |
| LLMs-from-scratch | 缓存/基线一致性、小而明确的因果实验 | 测试解释和验收方法，不是压测架构替代品 |

## 2. 先校正我们已有的能力

| 当前已有 | 真正要补的部分 |
| --- | --- |
| 四种单/多轮开闭环、constant/Poisson、有界准入 | 严格实验中的到达计划与追赶规则、突发/时间回放、目标压力证据 |
| 多指标 SLO、固定点/自适应搜索、有限预算、边界复测 | 对容量结论独立施加有效性约束，避免仅有延迟通过就确认容量 |
| 重复运行 median、MAD、CV、bootstrap median CI | 说明统计单位、预设精度目标和停止规则；不能把 Trial 中位数区间说成请求 P99 的置信区间 |
| 请求级联合 goodput，失败/取消留在分母 | 区分服务质量约束与内容正确性；为其他协议定义适用指标 |
| corpus 画像、生成、前缀/长度联合分布和性能比较 | 把已有能力组成版本明确、可一键执行且带验收标准的 workload |
| tokenizer、执行、调度指纹及条件核对 | 完整部署身份和可比较规则；区分机器验证与操作者声明 |
| SQLite、逐 Attempt/Turn、分组 HTML、外部观察 | 跨 Run 比较、回归判定、规模更大的交互读取和实验入口 |
| 独立 Go HTTP、后台 Metrics/Saver、客户端饱和测试 | 实际目标机器上的客户端能力范围和观察开销校准 |

依据：[Stage catalog](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/plugins/__init__.py:7>)、[调度](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/pipeline/scheduling/mechanics.py:97>)、[SLO](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/pipeline/scheduling/sweep.py:105>)、[重复统计](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/plugins/metrics/standard/distributions.py:20>)、[离线比较](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/corpus/compare.py:23>)、[goodput 合同](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/docs/sweep-slo.md>)、[已有报告](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/docs/request-analysis.md>)、[客户端验证](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/tests/performance/test_client_saturation.py:390>)。链接中的源码行号用于本次快照定位。

特别注意：catalog 已有 embedding/rerank Normalization，但 Executor 只登记 openai_chat。能转换数据，不代表能够调用对应端点并完成测量闭环。离线 compare 已核对多项指纹和条件，因此不能说我们完全没有可复现性；它也明确声明部署和缓存状态依赖操作者证明，不能自动验证远端真实状态。

## 3. MLPerf：学习实验约束和证据链

MLPerf 把数据集、质量目标、负载场景与规则共同定义为基准；性能数字需要满足对应实验条件才有比较意义。[官方基准说明](https://mlcommons.org/benchmarks/inference-datacenter/)

此前的 [MLPerf 源码分析](</Users/zcw/Documents/obsidian_repository/zzlong/知识库/AI-测试/大模型性能测试/MLPerf大模型推理测试实现与perf-benchmark差距分析.md:218>)已对照版本固定的 LoadGen、模型 workload、计时和统计公式。本次沿用其方法论，不把内部基准称为 MLPerf 合规实现。

**建议落地：**

- 每个实验独立记录 execution、load/sample validity、SLO、quality 四类结论。quality 未运行时为未验证，不伪造不通过，也不允许宣称质量已保持。
- 容量点只有在适用的有效性规则和 SLO 都通过后，才可提高已确认下界。客户端落后、数据耗尽或样本不足，需要保留具体原因。
- 实验定义预先固定测量窗口、最低时长、必要样本、重复/停止规则和 SLO。不能结果出来后挑最有利窗口。
- 尾延迟统计需要明确独立性、相关性和适用假设。多轮请求、缓存相关样本不能无条件套用独立 Bernoulli 检验；自适应反复查看结果还涉及顺序检验问题。

**职责：**应用层选择实验和组织判定；Scheduler 产生调度事实并根据有效结果搜索；Metrics 计算统计；Saver 保存正式事实；ResultReader/Exporter 展示证据。需要新增跨阶段正式事实时走契约和 schema 的受控改动，不让 HTML 或 Hook 临时定义容量真值。

## 4. GuideLLM：让计划压力与实际执行的差异可见

### 4.1 到达相关指标

GuideLLM 分别计算 dispatch delay（request_start - targeted_start）和 scheduled latency（request_end - targeted_start）；只有独立 arrival schedule 时才展示相关指标，闭环下不强行赋同样含义。[请求统计](</Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/schemas/base/request_stats.py:118>)、[指标适用性](</Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/benchmark/schemas/metrics.py:904>)

建议我们明确展示计划落后、客户端等待、请求传输延迟。先核对现有 target/offered/admitted 事实能表达的内容，只补缺少的合同；不能把包含排队的新延迟直接改名为现有 TTFT。闭环与开环应有各自适用性，不能声称一项修正指标解决了全部 coordinated omission。

### 4.2 饱和检测与前缀结构

GuideLLM 过饱和检测结合并发和 TTFT 的增长趋势、最小时长/样本与阈值，并对相关样本做有效数量限制；有 monitor/enforce 等策略。值得借鉴提前暴露问题和解释停止原因，但该机制是启发式，不等于正式统计有效性认证。[饱和检测](</Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/scheduler/constraints/saturation.py:481>)

Mooncake trace 转换根据前驱关系和 hash block 重建共享前缀，并验证长度结构。这可以帮助我们将 corpus 的前缀统计扩展为可复放的局部性 workload。[trace 转换](</Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/data/deserializers/trace_mooncake.py:83>)

### 4.3 不照搬的统计行为

这份 GuideLLM 在 usage 缺失时用 token_iterations 回填输出 token；名为 time_per_output_token_ms 的量包含 TTFT，而 inter_token_latency_ms 使用首末输出差除以 tokens-1。[token fallback](</Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/schemas/base/request_stats.py:180>)、[两项公式](</Users/zcw/Desktop/workspace/guidellm-main/src/guidellm/schemas/base/request_stats.py:259>)

因此共同名称不足以建立可比性。保留我们不以输出事件数冒充 token、显式不可观测的规则。

## 5. AIPerf：让重复实验与搜索结果能够支持决策

AIPerf 对成功 Run 的某个 metric/statistic 做跨 Run 聚合，过滤缺失和非有限观测；CI width 收敛逻辑要求至少两个及配置要求的重复数，并比较 Student-t 区间宽度与均值。[聚合](</Users/zcw/Desktop/workspace/aiperf-main/src/aiperf/orchestrator/aggregation/confidence.py:185>)、[收敛](</Users/zcw/Desktop/workspace/aiperf-main/src/aiperf/orchestrator/convergence/ci_width.py:55>)

我们已实现重复 Trial 的 bootstrap 中位数区间，改进应集中在每项统计的有效重复数、失败次数、精度和停止原因。正式容量点不能因过滤失败重复而只剩成功数据就通过；描述性统计可以只聚合适用值，但必须并列展示排除数量。重复运行区间、请求级分位数不确定性、SLO 超标概率是三个不同问题。

AIPerf 的搜索结果界面显示最高通过、最低失败、未夹住边界、非单调警告和停止原因。[结果展示](</Users/zcw/Desktop/workspace/aiperf-main/src/aiperf/operator/ui/components/sweep-winner-summary.js:110>)

建议我们的报告优先复用现有 sweep 事实，明确展示“已确认区间”和“未测/不确定区间”。例如 80 通过、100 失败、90 未完成时，可以报告已确认下界和失败点，不能直接给出“最大容量90”。在非单调或不稳定情况下，也不应强行推断单一容量边界。

需要警惕三点：

- AIPerf request_rate 超过追赶上限时会重设计划，无并发槽时跳过当前间隔；并非无条件维持原始 offered load。[实现](</Users/zcw/Desktop/workspace/aiperf-main/src/aiperf/timing/strategies/request_rate.py:265>)
- 其 replicate budget 的单样本路径产生零宽区间，不能借此声称单次实验已经精确。[实现](</Users/zcw/Desktop/workspace/aiperf-main/src/aiperf/orchestrator/search_planner/_replicate_budget.py:57>)
- network-adjusted 指标扣除 Run 平均 RTT 并截断到零；它是调整估算，不是实测服务端计算时间。[实现](</Users/zcw/Desktop/workspace/aiperf-main/src/aiperf/metrics/network_adjusted_analyzer.py:109>)

## 6. EvalScope：补协议和跨运行使用流程

### 6.1 生产时间回放

EvalScope workload_trace 校验请求正文、时间、标识和输出长度信息，将排序后的时间转成相对偏移并按 speed 缩放；其 open_loop 按绝对计划发起，落后时立即继续派发，并收尾已发出的请求。[trace](</Users/zcw/Desktop/workspace/evalscope/evalscope/perf/plugin/datasets/workload_trace.py:214>)、[调度](</Users/zcw/Desktop/workspace/evalscope/evalscope/perf/core/strategies/open_loop.py:114>)

建议采纳时间回放和模型身份映射，但保持本项目责任：Normalization 提供 recorded 数据，Scheduler 决定速度和到达。不要将请求凭据随 trace 回放，不要复制无限 task 收集。我们已有上下文 replay，并不等于已实现按生产时间戳施压。

### 6.2 质量、协议与报告

EvalScope 分别提供 run_task 质量入口和 run_perf_benchmark 性能入口；Responses 实现中可见请求构造、事件响应、usage/cached token 处理。应借鉴外部评测集成和端点完整实现，而不是把评分器塞进测量路径。[质量入口](</Users/zcw/Desktop/workspace/evalscope/evalscope/cli/start_eval.py:30>)、[性能入口](</Users/zcw/Desktop/workspace/evalscope/evalscope/cli/start_perf.py:32>)、[Responses](</Users/zcw/Desktop/workspace/evalscope/evalscope/perf/plugin/api/openai_responses_api.py:22>)

其跨 Run 报告组合延迟、TTFT、TPOT、吞吐和成功数据，并提供请求明细。建议在我们的 ResultReader 上补可比较性检查、条件差异和跨 Run 下钻。[报告](</Users/zcw/Desktop/workspace/evalscope/evalscope/perf/utils/report/generate_report.py:100>)

本次未证明 EvalScope 已完成“独立质量 Run 与性能 Run 的部署身份强校验”，不能把两个入口存在等同于我们所需的证据关联闭环。其 HTML 使用 Plotly CDN，不能仅依据 self-contained 描述认定完全离线可用。

### 6.3 不照搬的测量与搜索

本地 Responses 在 SSE framing 后取接收时间；非流式路径把 first_chunk_latency 设为 query_latency。我们的原始 bytes 取得时间和非流式 unavailable 合同应保留。[时间点](</Users/zcw/Desktop/workspace/evalscope/evalscope/perf/plugin/api/openai_responses_api.py:104>)

EvalScope 已有 SLA rate/concurrency 搜索及重复结果平均；我们也有 SLO 搜索，因此不是“再写一个二分搜索”的问题，更不应把平均多个 P99 当总体 P99。[SLA 实现](</Users/zcw/Desktop/workspace/evalscope/evalscope/perf/sla/sla_run.py:119>)

## 7. AISBench：学习实验编排和稳态证据

用户提供的 `benchmark` 目录是 AISBench，不能因为目录名泛化为 MLPerf。它区分质量与性能 workflow，task manager 根据任务模式组织运行。[workflow](</Users/zcw/Desktop/workspace/benchmark/ais_bench/benchmark/cli/workers.py:472>)、[任务选择](</Users/zcw/Desktop/workspace/benchmark/ais_bench/benchmark/cli/task_manager.py:24>)

值得借鉴的是可执行实验流程：准备、预热、施压、计算、报告各自完成且状态明确。我们应在应用层编排已有 Run；同一 Session 的 Turn 仍保持串行，不引入任意 DAG 执行来替代现有领域模型。

AISBench 在压力超时前没达到目标并发时提示，稳态计算器在没有稳定阶段时拒绝该阶段结果。[压力判断](</Users/zcw/Desktop/workspace/benchmark/ais_bench/benchmark/openicl/icl_inferencer/icl_base_api_inferencer.py:500>)、[稳态判断](</Users/zcw/Desktop/workspace/benchmark/ais_bench/benchmark/calculators/stable_perf_metric_calculator.py:168>)

我们已具备 overall、last30s、drop_first_20pct、steady_occupancy、steady_strip_10pct 五类窗口，缺口是把适用窗口与有效性结论接入实验决策。[本项目窗口](</Users/zcw/Downloads/sangfor/性能测试工具/perf-benchmark-refactored/perf_benchmark/plugins/metrics/standard/windows.py:37>)

不要移植 AISBench 的固定 2% 并发容差、1ms 恢复时间或并发裁剪。它们是特定实现选择，不是普适稳态标准；并发稳定也不能证明缓存已经预热或服务性能无漂移。[常量与窗口实现](</Users/zcw/Desktop/workspace/benchmark/ais_bench/benchmark/calculators/stable_perf_metric_calculator.py:13>)

## 8. vLLM：学习负载维度和部署实验，不照抄计量口径

### 8.1 已核实的实现

本地 vLLM 的 `get_request` 提供 Gamma 到达间隔，burstiness=1 对应指数分布，支持 linear/exponential ramp，并消费 trace timestamp。它先计算累积时间，再按起点加偏移等待；固定速率时还会把累积间隔整体缩放到预期总时长。[源码](</Users/zcw/Desktop/workspace/vllm-main/vllm/benchmarks/serve.py:394>)

这意味着应借鉴绝对时间计划与突发参数的可解释性，但不能把该归一化后的有限序列直接等同于未经条件化的原始 Poisson 样本。其 ramp 按请求序号进度计算，也不能不加说明地解释为按墙钟时间的 ramp。

数据层包含 RandomDataset 的共享前缀、随机长度和 TimedTrace 的时间/输入输出长度/前缀 hash 数据；sweep 层分别传递 serve 参数和 bench 参数。[随机负载](</Users/zcw/Desktop/workspace/vllm-main/vllm/benchmarks/datasets/datasets.py:557>)、[TimedTrace](</Users/zcw/Desktop/workspace/vllm-main/vllm/benchmarks/datasets/datasets.py:1437>)、[部署/负载组合](</Users/zcw/Desktop/workspace/vllm-main/vllm/benchmarks/sweep/serve_workload.py:57>)

### 8.2 对我们的改进

1. 把短输入长输出、长输入短输出、长上下文、多轮增长、共享前缀、冷热缓存条件组织为场景包；复用 corpus 现有能力，避免重复生成器。
2. 时间回放由 Scheduler 消费准备好的不可变时间数据，决定到达、缩放、追赶与取消。数据源仅提供事实，不控制调度策略。
3. 先把“到达落后时发生什么”定义清楚，再增加 Gamma/突发/ramp。保留有界队列，无法施压时明确判定，不无限创建 task。
4. 增加应用层实验矩阵：部署参数变化产生独立 Run；同一部署内负载扫描仍使用已有 Trial。不要让 Scheduler 启停服务或解释 GPU 参数，也不增加领域层级。

### 8.3 不直接采用的行为

vLLM 这份源码在输出 token 数缺失时会重 tokenize，有些路径没有 tokenizer 时使用 1；对 output_len<=1 的请求，goodput 使用 TPOT=0。[计算实现](</Users/zcw/Desktop/workspace/vllm-main/vllm/benchmarks/serve.py:587>)

我们的正式结果要求实测、估算、不可观测分离，因此不能复制这种 fallback。跨工具校准必须核对 token 来源、分母、首/末输出和协议结束边界，不能只对齐 TTFT/TPOT 名称。

## 9. LLMs-from-scratch：学习可解释实验和正确性对照

这个项目主要是模型构建、训练和推理教学代码，不应与服务压测器按同一张功能清单排名。

其 KV cache 示例先对完整 prompt 计算，再逐个输入新 token；缓存关闭路径重新计算当前上下文。配套测试在相同随机种子下比较缓存与基线输出，独立计时示例在 CUDA 计时边界同步。[缓存生成](</Users/zcw/Desktop/workspace/LLMs-from-scratch/ch04/03_kv-cache/gpt_with_kv_cache.py:280>)、[一致性测试](</Users/zcw/Desktop/workspace/LLMs-from-scratch/ch04/03_kv-cache/tests.py:32>)、[计时示例](</Users/zcw/Desktop/workspace/LLMs-from-scratch/ch04/03_kv-cache/gpt_with_kv_cache.py:337>)

可以借鉴两件事：

- 为每个业务场景提供可解释的变量：输入增长主要增加哪类工作，输出增长改变什么，共享前缀意味着什么，哪些结论还需要服务端证据。
- 优化验收同时检查正确性与性能。客户端 fixture 可严格比较输出/事件/计数；真实模型质量用适当评分，不强求不同量化或随机采样下逐 token 完全一致。

这些教学例子不能证明 HTTP TTFT 就是 GPU prefill 时间；GPU 同步不应加到压测客户端热路径。我们不需要把模型训练或 KV cache 实现搬入内核。

## 10. 改进项与验收方式

| 改进项 | 所有权 | 最小验收证据 |
| --- | --- | --- |
| 固定 workload 与比较条件 | 应用层 + corpus + 配置冻结 | 数据/模板/输出策略变化能被指出；主动变化项与意外变化项可区分 |
| 负载有效性与容量判定 | Scheduler 事实 + Metrics + 应用层 | 刻意限制客户端后，延迟虽通过也不能确认目标容量；未受限点可正常确认 |
| 绝对到达与时间回放 | Scheduler + 公共 scheduling | 可复现计划；记录实际落后；有界过载；取消后保留已执行事实 |
| 统计精度与重复实验 | Metrics + Scheduler 停止规则 | 独立重复数、统计单位、区间、终止原因齐全；预算耗尽不伪装收敛 |
| Embedding/Rerank/Responses | 各自 Executor Plugin | 每个端点从 mock 协议到 SQLite/报告的完整闭环；不适用 token 时延不填零 |
| 内容质量关联 | 独立评测工具 + 应用层 | 模型或量化/模板配置不匹配时，旧质量证据不能背书新性能结果 |
| 部署实验矩阵与回归报告 | 应用层 + ResultReader/Exporter | 每个 Run 可追溯；比较条件一致性可核对；不选最好一次、不平均 P99 |
| Web/TUI 与规模化读取 | 应用层 | 与 SQLite 值一致；失效/部分结果可见；页面读取不阻塞请求路径 |
| 客户端能力与观察开销 | 独立性能验证工具 | 同负载重复测 CPU/RSS、计划落后、收流尾延迟和计数，保留不达标结果 |

### 10.1 第一批：可信容量闭环

选一套实际部署的 Chat workload，固定身份、准备条件、窗口和负载；在原有 SLO 搜索中接入明确的负载/样本有效性证据。报告同时展示目标速率、实际施压、失败/取消、样本覆盖和每次复测。

优先把当前能产生的事实用完整，不先构造通用策略框架。新增事实和判定需正式持久化；在此之前可以用现有 `demand_limited` 等规则开展受限实验，但不能声称它已经替代了完整有效性设计。

### 10.2 第二批：代表性与业务覆盖

完成一个时间回放/突发 Scheduler 场景，以及一个真实需要的新增 Executor。业务以 RAG 为主时优先 Embedding/Rerank；以 agent API 为主时优先 Responses。多模态取决于需求和测量合同，不一次铺满。

每个插件先明确输入输出、Host 固定的不变量、哪些业务策略可替换，再实施。协议支持必须包含取消、错误、usage、非流式/非文本 unavailable 和最终报告，不能只新增请求发送函数。

### 10.3 第三批：实验产品化

增加部署条件矩阵、跨 Run 回归和交互入口。复用现有 HTML、Console、结果服务与观察能力；当前离线 HTML 把全部终态数据交给浏览器，大规模交互应通过 ResultReader 分页，不能静默截断请求。

实验清单只索引各个 Run 的 SQLite 与配置，不复制权威指标成为第二套结果库。准备环境和服务启停属于应用/部署工具，Hook 仅承担其许可的观察与集成。

## 11. 明确不照搬的部分

- 不因参考项目有多进程就重建我们的运行架构；先测现有 Go 路径的真实瓶颈。
- 不以估算 token、缺失填零或成功样本分母替代我们已有的正式事实。
- 不把窗口裁剪等同于预热，不把并发占用稳定等同于服务热状态或延迟统计稳定。
- 不把前缀复用率当缓存命中率，不把 GPU 曲线当单请求归因或整机功耗。
- 不把外部质量评测的响应正文放进性能 Run SQLite 或 Hook。
- 不为对齐某工具增加兼容层或第二套 plugin registry；沿用八 Stage、窄 Context 与 Host/Plugin 分工。
- 不将正式 MLPerf 提交、分布式压测、完整模型训练作为当前最小闭环的前置条件。

## 12. 本次证据范围

本项目 HEAD：`42c2acd3aa9b564cbca80982b496ee1f91ab8c25`。研究开始时，除检索索引变化外有一份既有未跟踪研究文档，本次不修改它。没有执行各项目完整测试或真实服务性能对照。

LLMs-from-scratch HEAD：`c41a0229e67b367d2489b1316a1d63e675171d58`。vLLM 目录无 Git 元数据，不能凭目录名或既有研究报告推断 commit；本次关键文件 SHA-256：

| 其他本地项目 | 版本/工作区证据 |
| --- | --- |
| EvalScope | HEAD `0e383e5fd2cf20882d14ac6ad3c8cd4e0a72bd95`；存在 `evalscope/perf/plugin/datasets/trie.py` 删除，不能把它计为当前可用实现；另有未跟踪索引 |
| AISBench | HEAD `0317fdeec7d0fe186657e9d843cb4a6a860731ca`；未跟踪 `.DS_Store` 与索引 |
| GuideLLM | 无 Git 元数据；`src/guidellm/scheduler/constraints/saturation.py` SHA-256 `4a50fcd4e736e418531aafb3ed89714c01d4227cdb86a14532ccf517eb89c561` |
| AIPerf | 无 Git 元数据；`src/aiperf/timing/strategies/request_rate.py` SHA-256 `046155d303937b306fb45171f4ada7b1c49134aff4f77ec6b646fc4168595e8f` |

| vLLM 相对文件 | SHA-256 |
| --- | --- |
| vllm/benchmarks/serve.py | `5fc51a027ed81ba29a51edf8c7d4f4e5685c22162233a73ec186bd1967d77743` |
| vllm/benchmarks/datasets/datasets.py | `bd7f7e1a3f442901656e6dbdd5574301144dcc13f2dab6e306df1b2a9f903bd2` |
| vllm/benchmarks/sweep/serve_workload.py | `8833625bceee34627af5f49736318a36ca6fee3073716ab135f88057ed7f1b84` |

“未形成闭环”指本次检查的 catalog、调度、统计、corpus、结果接口和入口范围，没有用 README 缺一行文字证明全仓不存在功能。外部项目实现仅代表所读快照，不代表其最新版本或任何性能优劣排名。
