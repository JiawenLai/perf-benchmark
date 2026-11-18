# AISBench 与 perf-benchmark 源码对照

2026-11-18。对照 [AISBench/benchmark 的 5205238](https://github.com/AISBench/benchmark/tree/5205238fbaaff7dfb1894c5f7745cc1eae00529b) 与 [perf-benchmark 已合入主线的 07f334d3](https://github.com/Loading-Universe/perf-benchmark/tree/07f334d3123f403c806fa3933bcda09390ce5606)。本文以服务化性能测试为核查重点，同时列出 AISBench 整个产品的范围。历史源码报告使用的 AISBench 是 0317fde；本地开发分支和未提交改动均未计作已合入能力。

## 对差异的归因与本次实现

| 可复现的现象 | 归因 | 本次交付 |
| --- | --- | --- |
| 原生 stable、P75、N 或单请求吞吐列发生变化，旧的跨工具提取仍可能通过 | 本方验收漏项。旧比较器只抽取 total 的部分列。用户运行 standard 时也没有 AISBench 原生整表 | 复用现有 runner，校验两张原生表全部请求行、汇总行、统计列、值、单位及上游缺项。普通 CLI 可选择同一参考公式，Console、SQLite 和封存汇总均可读取 |
| 首帧只有 role 时两个 TTFT 不同，末帧是 usage 时两个 TPOT 不同 | 两种公开的测量定义。都能从各自的源事件重现 | standard 保留首输出语义。参考窗口记录首末参考帧并按固定版本计算；同一次 socket read 的帧允许等时 |
| 前一个 usage 给出输出数，后一个 usage 只给出输入数 | AISBench Chat 整体覆盖计数，其汇总代码又把 0 变为 null，继而用 tokenizer 重算。只看标准 usage 会算错参考表 | 保留参考帧的 usage 快照和当前 Turn 的重试关系。可选相同本地 tokenizer 在事实移交前恢复计数并标注来源。缺必要输入时保留 unavailable 及仍能确定的 N |
| stable 选出的全部明细均成功，汇总却可以报 Failed Requests | 固定版本 AISBench 的索引缺陷。它在压紧的成功明细上取得位置后用该位置索引全量成功标记，前面插入失败行即可复现 | 参考表复现该版输出。鉴定真实请求状态仍以 SQLite Turn、Attempt 为据。另行用完整来源复核后方可将上游升级为新基线 |

18 个固定场景由指定 AISBench 源码的 Chat 客户端、RequestOutput、SQLite 和原生 summarizer 生成参考结果。在相同事实和 tokenizer 下，参考表显示的 1,555 个单元格逐字段一致。缺少相同 tokenizer 时，1,391 个单元格仍可核对，涉及重分词的 164 个原生数值保留不可用原因。完整生成、比较命令与场景清单位于[验收说明](../../benchmarks/cross_tool_runners/evalscope-aisbench.md)，产品入口见[用户指南](../user-guide.md)。

两组真实回环 HTTP 各发 4 条 Chat。第一组由服务给出完整 usage，第二组只有输入计数并启用同一 tokenizer。把实际发送的 messages、响应 JSON 和本方接收时点交给固定版本的官方汇总器，原生显示的 152 + 152 项逐一相等；同一 Run 从 SQLite 与封存后的 Parquet 读取的两张表也分别相等。

最终版本的本机开销对照按关、开、开、关顺序运行。每轮独立客户端在 C8 发 128 条相同请求，固定 mock 省略所有 usage，两边共享同一独立进程内的服务。四轮均完成 128/128。开启参考表和分词时，全 Run 客户端 CPU 为 1.94、1.83 秒，关闭时为 1.22、1.26 秒。进程峰值 RSS 从约 233 MiB 到约 252 MiB。standard 的 workload_rps 四轮依次为 95.39、93.91、95.19、92.21 req/s。这组数包含 tokenizer 加载、统计与收尾，不能单独归因为收流。此前对基线和开发中版本各运行了一次默认路径校准，C1 均通过，C1000 均因预热失败而未过，正式测量各完成 1,000/1,000。新增路径仍缺固定压测机的高并发验收和真实模型复测。

下文的“已合入”与差距矩阵均以 `07f334d3` 为基线。上述本地实现覆盖固定 Chat 参考表，跨工具实时发压、更多协议、数据集、引擎计数器和专用评测任务的验收边界见后文。

## 哪些结论可以成立

1. 已有四组真机对照支撑特定 Chat 工作负载下的正文、usage、到达顺序和部分性能指标。已有原生 runner、逐请求事实和复算工具可以继续使用。
2. 两套原生指标在固定事件输入上就有确定的数值差。部分差异还能使一边有值、另一边没有这一行。仅调整单位或容差无法建立全量一致性。
3. 可兑现的目标是：在指定 AISBench 版本和功能范围内，对同一份事实逐字段复现它的输出；对于两次独立发压，把请求、计数、窗口与预先定义的性能门槛分别验收。一次实时运行的网络读时点无法由另一次运行逐值保证。

## 已有合入分别解决了什么

| 现有工作 | 可复用部分 | 证据边界 |
| --- | --- | --- |
| #91、#104、#110 及后续 TTFT / fail-cancel 实验 | 服务端协议事实、首输出谓词、失败/取消样本与逐间隔 ITL 诊断 | 可解释同名指标的差异。比较链路本身不会为用户产出 AISBench 的整张结果表 |
| #105、#127 | AISBench 等待点的调查和复测 | 早期约 11.7 秒等待未复现，原始原因未定位 |
| #138 真机对照 | Qwen3.5-4B，SGLang / vLLM × 随机 / 共享前缀，每组每工具 128 请求，C8。逐请求正文、usage、ASGI 到达顺序均已核对。共享前缀两边分别同为 31,488/65,536 和 337,920/393,216 命中 | 四组通过该次门槛，平均 TTFT 差绝对值最大 11.497 ms，平均 TPOT 差绝对值最大 0.1409 ms/token。SGLang 共享前缀的 TTFT P95 差为 −76.769 ms。另有一次主机睡眠中断，服务端完成 87 条、客户端落盘 79 条。保留该失败 |
| 质量检查、Observation、prefix warmup 等后续合入 | 已有质量规则/Judge 接口、usage 诊断、缓存预热、命中证据和 Trial 结果存储 | Judge、服务计数器和缓存各有自己的输入及验收条件。仅凭功能存在不能认定其与 AISBench 的评分、采样或缓存插件等价 |

已合入的 AISBench runner 启动官方 CLI，固定 `--num-warmups 0`、单 worker，并记录平台适配。它适合做参考端。普通用户运行我们的 CLI 时，生效的是已注册的 standard Metrics。两个入口回答不同的问题。这是已有对照通过、日常报告仍有差异的一个可定位原因。[真机记录](../real-serving-cross-tool-validation-2026-11-09.md) · [历史口径表](cross-tool-metric-contracts-2026-10-13.md) · [runner](../../benchmarks/cross_tool_runners/evalscope_aisbench.py) · [主线插件注册表](https://github.com/Loading-Universe/perf-benchmark/blob/07f334d3/perf_benchmark/plugins/__init__.py)

具体到比较器，`extract_aisbench()` 只选择 CSV 的 `Stage == "total"`，从 8 个请求指标里抽取 4 个时延指标，每个只抽 Average、Median、P90、P99；12 个汇总字段取 8 个。原生文件仍在，归一化断言看不到 stable、P75、N、逐请求吞吐分布和其余汇总列。即使这些字段发生漂移，这条比较路径也可能全绿。建议复用 runner 和原生文件，将逐字段校验放在这个明确的缺口上。[已合入的提取逻辑](https://github.com/Loading-Universe/perf-benchmark/blob/07f334d3/benchmarks/cross_tool_runners/evalscope_aisbench.py#L389-L435)

## 一个可以重复复算的反例

设流式 Chat 在 0 ms 开始，5 ms 收到 role-only，60、80、115 ms 各收到一个文本事件，140 ms 收到 usage-only，185 ms 收到 DONE。服务报告 7 个输入、8 个输出 token。为隔离公式差异，假定两个客户端对同一事件记录相同时间。把上述固定时间送入 AISBench 的 `derive_request_metrics` 和 `DefaultPerfMetricCalculator.calculate`，并把对应内容事件、结束时间和 usage 送入主线的 `request_values` 和 `itl_values`，结果如下。这里执行了公式和参考计算器，未执行网络收发。

| 指标 | AISBench 原生 | perf-benchmark standard，时延统一成 ms |
| --- | ---: | ---: |
| TTFT | 5 | 60 |
| E2EL / E2E | 140 | 185 |
| TPOT | (140−5)/7 = 19.285714；原生表显示 19.3 | (115−60)/7 = 7.857143 |
| ITL 样本 | 55、20、35、25；原生均值显示 33.8，N=1 | 20、35；均值 27.5，共 2 个间隔 |
| 单请求 PrefillTokenThroughput | 7/0.005 = 1,400 tok/s | 7/0.060 ≈ 116.67 tok/s |
| 单请求 OutputTokenThroughput | 8/0.140 ≈ 57.1429 tok/s | decode_throughput 使用 7/0.055 ≈ 127.27 tok/s，回答另一问题 |

AISBench 的 `BaseAPI.stream_infer` 在 POST 前记起点，对响应分行、解码、剔除空行/comment/id/DONE 后，在 JSON 解析前记点。因此 role、finish 或 usage 帧均可能改变结果。我们的 Rust transport 在读取 bytes 时记时，协议 decoder 判断是否为输出，Metrics 分别使用首输出、末输出和协议完成事实。同一次网络 read 中的多个输出可以获得相同时间。即使选中了同一组逻辑帧，两个客户端的实际采样位置仍有差别。[AISBench 收流](https://github.com/AISBench/benchmark/blob/5205238/ais_bench/benchmark/models/api_models/base_api.py#L482-L510) · [参考公式](https://github.com/AISBench/benchmark/blob/5205238/ais_bench/benchmark/utils/perf_details.py#L11-L30) · [我们的公式](https://github.com/Loading-Universe/perf-benchmark/blob/07f334d3/perf_benchmark/plugins/metrics/standard/formulas.py#L187-L275)

## 默认性能表的逐项映射

| AISBench 字段 | 我们已有的事实或视图 | 对齐条件或缺口 |
| --- | --- | --- |
| E2EL、TTFT、TPOT、ITL | e2e、ttft、tpot、itl、time_to_last_output、response_drain | 需指定帧筛选、起止时钟、重试后起点及不可用值。已有 SQLite 里的首末内容时间和 ITL 统计无法反推每个 role/usage 时间 |
| InputTokens、OutputTokens | input_tokens、output_tokens、服务端 usage、离线 tokenizer 画像 | 优先逐请求比原始 usage。AISBench 在指定缺失条件下按 input 或 prediction 编码，多模态分支可给 0。我们的实测、估算、未知需保留来源。复现 fallback 要锁定 tokenizer、模板、被编码的字符串和特殊 token |
| OutputTokenThroughput、PrefillTokenThroughput（逐请求分布） | 已有 usage、prefill_throughput、decode_throughput | 参考端逐条算 output_tokens/E2EL、input_tokens/TTFT，再做分布；后者对零或无效 TTFT 有专门处理。逐请求速率均值与全场 token/s 需分别验收 |
| Benchmark Duration | window_duration 和时间边界 | default 使用有效明细最大 end 减最小 start。失败占位仅含 success，可影响请求总数而不延长这个窗口。不能直接代入 Trial 墙钟时长 |
| Total / Failed / Success Requests | offered、admitted、完成和终态 Turn、逐 Attempt | 指定逻辑请求 ID、待发、取消、重试耗尽和损坏记录的归属。AISBench 异常重试可清空 time_points；我们保留各 Attempt，用最终 Attempt 决定 Turn |
| Concurrency、Max Concurrency | successful_concurrency、actual_in_flight_concurrency、target_concurrency | AISBench 默认并发是 sum(E2EL)/duration，Max 是配置值；stable 对平均并发再按配置上限截断。直接比较最大观测在途数会选错列 |
| Request Throughput | workload_rps、到达率、完成率、goodput | 参考分子为成功数。复算时锁定阶段和 duration，不能代入 offered、重试次数或 SLO 合格数 |
| Total Input Tokens、Total Generated Tokens | total_prompt_tokens、total_completion_tokens | 同一组有效请求逐条对齐 token 来源，再求和。零值和未知会改变样本量 |
| Input / Output / Total Token Throughput | workload_prompt、workload_completion、workload_total；active/effective 系列 | AISBench 三列分别为输入、输出及两者之和除阶段 duration。先比总数，再比窗口边界，最后比速率 |
| Average、Min、Max、Median、P75、P90、P99、N | 成功 cohort、DuckDB 分布、ITL 池化 | AISBench 用 NumPy 线性百分位，可配置 P1–P99；参考时间统计先在秒上 round 到 4 位，再转 ms。主线查询用 quantile_disc，固定分位列表不含 P75。实算样本 [10,100] 的 P99 分别为 99.1 和 100。AISBench 的 ITL/TPOT 表 N 统计有非零 decode 间隔的请求，ITL 数值却按间隔池化 |

两个容易漏掉的边界：上游非流式分支给 TTFT/TPOT 填 0，整列和为零时计算器可移除该列；单输出 token 在混合流式组里可能贡献 TPOT=0。本次计算器验证中，一条 singleton 和一条 TPOT=15 ms 的请求合并后，AISBench 显示平均 TPOT=7.5 ms。我们的主指标保留 unavailable 及其原因。要复现参考表，零、缺列、空样本和数值都是验收对象。[AISBench 明细转换](https://github.com/AISBench/benchmark/blob/5205238/ais_bench/benchmark/summarizers/default_perf.py#L155-L196) · [统计、N 和单位](https://github.com/AISBench/benchmark/blob/5205238/ais_bench/benchmark/calculators/base_perf_metric_calculator.py) · [我们的分布查询](https://github.com/Loading-Universe/perf-benchmark/blob/07f334d3/perf_benchmark/plugins/metrics/standard/distribution_calculations.py#L52-L88) · [我们的窗口指标](https://github.com/Loading-Universe/perf-benchmark/blob/07f334d3/perf_benchmark/plugins/metrics/standard/window_calculations.py)

## 产品能力与缺口

| 能力 | 主线可复用部分 | 要达到等价还须验证或建设 |
| --- | --- | --- |
| 数据集、合成负载、多轮 | HF Loader、大量 Normalization、Selector、离线 generate/stats/compare、Session 串行、多种 trace replay | 逐配置对齐 split、采样、few-shot、prompt template、最大输出长度、历史拼接、截断和实际请求摘要。同名 GSM8K/BFCL 只能证明有入口；目前无逐数据集配置覆盖清册 |
| 服务协议和模型 | Chat、Completions、Responses、Embedding、Rerank 五个 Executor | AISBench 有 MindIE Stream、TGI、Triton、VITA、vLLM 自定义等适配器。同为 OpenAI-compatible 的服务应先复用现有协议，通过 wire fixture 核对；其余各自验证请求 schema、流结束、usage、异常。HF 本地、HF-VL、vLLM offline VL 等仍属独立执行能力 |
| 负载、限并发、pressure、回放 | Session/Turn 开闭环、constant/Poisson/Gamma、ramp、trace timeline/causal、stop/drain、重试 | 上游按请求进度生成线性/指数 RPS，正 burstiness 走 NumPy Gamma；固定 RPS 时还会按整段时长归一化。我们 RateClock 在线用 Python RNG。相同 seed 和 target RPS 不能推出相同到达序列。pressure 的重放/停止、多轮占槽和超时时在途请求需分别比对 |
| 多并发 sweep、性能报告 | comparison/repetition Trial、sweep/capacity、ResultReader、HTML/Web、SQLite/Parquet | AISBench 组合 batch size × 模型 × 数据集，批报告含吞吐饱和诊断和推荐并发。需对齐点位、选优规则、复用结果和缺失点处理；只有用户需要交换原生文件时才需复现文件结构 |
| stable stage | overall、hold、steady_occupancy、steady_strip_10pct 等窗口均已实现 | 上游从第二个使并发达到 max 的 start 事件起，至最后达到 max 的事件止，按 start 落在闭区间选样；可跨中间低谷，找不到起点可报错。我们的 steady_occupancy 找满足占用阈值和最短时长的连续区间。需独立比窗口端点、入选 ID 和并发，尤其是同时 start/end、仅一次达到 max |
| Prefix cache | 共享前缀生成、预热、token 画像、命中可观测性、两后端真机证据 | AISBench 自带 prefix_cache 插件，含多模态说明。需按插件配置比较前缀分组、token IDs、冷/热状态、实际命中及来源。合成目标比例与后端实测比例须分列 |
| 投机解码 | output_tokens_per_event_estimate、speculative_acceptance_proxy、可选 Observation | 上游按服务端前后快照差出 drafts、draft tokens、accepted tokens、acceptance rate、acceptance length 和逐位置接受率。仅看 SSE 不能恢复这些量。需同服务计数器、隔离其他流量，测试无活动、缺标签和进程重启。引擎侧诊断可接入已有采集链；正式报告需可靠事实来源 |
| 精度、Judge、多模态、Agent 与异常检测 | response quality、Judge 接口、BFCL 等负载、多轮/AgentX 回放，可同独立 eval 产品分工 | 上游有 infer/eval/judge、PPL、主客观评估、多模态生成、SWE-bench、Harbor、τ²、logprobs 和异常检测。性能回放不能证明 agent 任务成功，质量检查也不能证明评分器等价。需逐任务明确执行者、输入、评分脚本和金标；本次未审计独立 eval 产品 |
| 运行、复用与展示 | CLI/Web、生命周期、取消、增量可靠落盘、结果留存和离线报告 | 上游可对既有推理结果 eval/viz、用 reuse 复用产物，部分 agent 任务支持清理异常 case 重跑。现有 Run 读取、请求内重试、任务级复跑的语义不同；需独立验收恢复边界、身份和结果去重 |

产品矩阵按能力族列出，详细指标表覆盖 default 计算器的 8 个请求字段与 12 个汇总字段。数据集所有配置、平台插件及各专用评测器尚未逐个执行，产品全覆盖率未知。[AISBench CLI](https://github.com/AISBench/benchmark/blob/5205238/ais_bench/benchmark/cli/argument_parser.py) · [发流算法](https://github.com/AISBench/benchmark/blob/5205238/ais_bench/benchmark/tasks/utils.py#L459-L542) · [稳态算法](https://github.com/AISBench/benchmark/blob/5205238/ais_bench/benchmark/calculators/stable_perf_metric_calculator.py) · [原生批报告](https://github.com/AISBench/benchmark/blob/5205238/ais_bench/benchmark/summarizers/perf_batch.py) · [投机统计](https://github.com/AISBench/benchmark/blob/5205238/ais_bench/benchmark/spec_decode/calculator.py) · [专用任务](https://github.com/AISBench/benchmark/tree/5205238/ais_bench/benchmark/tasks) · [我们的调度时钟](https://github.com/Loading-Universe/perf-benchmark/blob/07f334d3/perf_benchmark/pipeline/scheduling/mechanics.py) · [我们的稳态窗口](https://github.com/Loading-Universe/perf-benchmark/blob/07f334d3/perf_benchmark/plugins/metrics/standard/windows.py)

## 怎样验收“结果一致”

| 顺序 | 可交付的行为 | 通过条件 |
| --- | --- | --- |
| 1. 固定参考版本和输入 | 扩展已有 AISBench runner，保存原生明细、time_points、配置、依赖版本和原生表；按逻辑请求 ID 配对。覆盖 role/usage/DONE、同读多帧、单 token、非流式、缺 usage、失败/取消/重试和冷/热缓存 | 每个用例都有原生输出或原生失败状态。能从明细重现列名、值、样本数、缺列原因和显示精度，升级 AISBench 时能看到差异 |
| 2. 复现 default 与 stable | 同一份冻结事实分别喂给官方计算器与我们的版本化 Metrics 实现；复用既有 MetricsRuntime → Saver → ResultReader。按实现需要扩展最小计时事实，保护正文边界，核验热路径代价 | 窗口端点、入选 ID、分子、分母、N、单位、可用性和最终原生显示值逐项相同。未舍入浮点按运算精度检查。旧库缺任一必要事实应能指明缺项 |
| 3. 验证真实发压 | 固定正文摘要、tokenizer、模板、服务参数和初始缓存，记录目标到达、实际到达及服务端 usage，先复用已有 C8 四组，再覆盖新协议和压力模式 | 固定数据的请求身份和可核对计数逐项相等；独立运行的时延/吞吐用事先固定的门槛、轮次和分位数。保留失败轮次，缺服务端证据的结果标记未验证 |
| 4. 关闭产品级差距 | 建立每个上游入口/配置到本方入口、负责人、fixture 和结果的对应清册；服务协议归 Executor，负载归 Scheduler，数据集归准备阶段，评分任务明确归属 | 能由用户从正常入口运行并取得可读结果。缺后端、未跑、只覆盖部分配置的项目分别列出；覆盖率分母固定到版本 |

第一项交付应当很小：用同一条带 role、文本、usage、DONE 的 Chat 响应，产出能从 ResultReader 读出的参考版八行请求指标和十二行汇总指标，和官方计算器逐列比较；同时保留 standard 的原有计时定义。这个闭环能同时暴露采集缺失、公式错误和报告遗漏。只有显示字段差异时改 Exporter；若缺 role/usage 的时间，必须回到采集与事实契约。在诊断目标只是复算参考产物时，可以直接使用 AISBench 留存的 time_points，省去修改在线收流路径。
