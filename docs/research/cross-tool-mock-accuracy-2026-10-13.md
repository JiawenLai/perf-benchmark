# 六工具受控 Mock 指标准确性实测

日期：2026-10-13。主要证据为 [comparison.json](../../benchmarks/reports/cross-tool-mock-2026-10-13/comparison.json)、各实验目录中的原生报告、服务器发送记录和本工具的 SQLite / ResultReader 请求事实。

Git 保留本报告、[精简结果摘要](evidence/cross-tool-mock-accuracy-2026-10-13.json)和重跑代码；原始日志、SQLite / Parquet、工具原生报告及完整运行目录只保留在本地。本文指向 `benchmarks/reports/` 的原始证据链接仅在拥有对应本地文件时可访问，重新运行可生成新的原始证据。

## 结论与验收状态

本轮实际运行了 perf-benchmark、vLLM bench serve、EvalScope、AISBench、GuideLLM 和 AIPerf 的客户端代码。基线覆盖串行 C1、并发 C4，每个工具、每种并发至少有三次完整实验；每次 40 个测量请求，全部成功，输入 token 总数 1,280、输出 token 总数 320。除 GuideLLM 的部分延迟尾部与一次 TTFT 均值外，基线中被判定为可比的指标通过预先设置的差异门槛。

这不是“六个工具所有指标完全一致”的验收。比较文件保留 **9 个失败检查**：8 个来自 GuideLLM 的 TTFT / E2E 延迟对照，1 个来自 vLLM 对 inline usage 中输入 token 数的处理。另有 GuideLLM 两次尾部场景原生报告仅收齐 19 / 20 个请求，实验完整性检查失败；同配置重试收齐 20 / 20，两个失败原始记录仍然保留。

本工具独立事实校验覆盖修复后的 **15 个实验，全部通过**；另外保留修复前两次 `window_duration` 校验失败。这轮发现并修复了本工具公开 `window_duration` 的 1,000 倍单位错误。请求时钟、TTFT / TPOT / ITL / E2E 公式和压测负载门槛没有因此改变。

本次证据证明的是受控文本 Chat Mock 下的请求事实与统计结果。没有运行真实 GPU 推理服务，不能据此作生产容量、模型 tokenization 或完整多模态 / 全协议兼容结论。

## 实验边界与原生入口

| 工具 | GitHub | 本次实际执行路径与限定 |
| --- | --- | --- |
| perf-benchmark | 当前仓库 | 正式 `uv run perf-benchmark run <Run.yaml>`；读取实际 SQLiteResultReader；使用实际 Rust HTTP 执行路径。 |
| vLLM | [vllm-project/vllm](https://github.com/vllm-project/vllm) | 调用原始 `vllm.benchmarks.serve.benchmark`；原始 scheduler、HTTP/SSE parser、`calculate_metrics` 保留；不启动推理 engine。 |
| EvalScope | [modelscope/evalscope](https://github.com/modelscope/evalscope) | 调用原始 `evalscope.perf.main.run_perf_benchmark`；加载本次所需的 OpenAI、line-by-line serving plugin，跳过无关 accuracy / dataset 注册。 |
| AISBench | [AISBench/benchmark](https://github.com/AISBench/benchmark) | 调用原始 `ais_bench.benchmark.cli.main`、原始 API executor 和 metric calculator；有下文注明的 macOS 进程与进度 IPC 适配。 |
| GuideLLM | [vllm-project/guidellm](https://github.com/vllm-project/guidellm) | 官方 `guidellm run --config <scenario.json>`；本地 snapshot 安装版本 `0.5.0.dev0`。 |
| AIPerf | [ai-dynamo/aiperf](https://github.com/ai-dynamo/aiperf) | 官方 `aiperf profile`；本地 snapshot 安装版本 `0.13.0`；显式启用 server token count。 |

外部源码目录为 `/Users/zcw/Desktop/workspace/{vllm-main,evalscope,benchmark,guidellm-main,aiperf-main}`。vLLM、GuideLLM、AIPerf 目录没有可用 `.git`，其 commit 记录为 null。最终来源清单能读取 EvalScope 与 AISBench 的 Git 元数据，但这些身份在全部测量结束后采集，不能倒推成每次实验开始前的 Git 检查。源码文件 SHA 与可用的 working-tree 状态一同保留。工具环境位于 `/tmp/perf-benchmark-cross-tools-2026-10-13/`，使用 Python 3.12.9；GuideLLM / vLLM 复用同一个 CPU 环境，vLLM 不需要 GPU runtime。

vLLM adapter 仅排除 CLI dataset 构造、tokenizer factory 和无关 engine utility 的五个导入，加入延迟求值的类型注解；原始 `serve.py` 的全部 **22 个函数 / class AST 节点保持不变**。请求观测只在原始 transport 计算完 `RequestFuncOutput` 后保留对象引用，实验结束后才序列化；不替换计时或指标公式。它属于“原生 benchmark 的程序调用”验证，不能等同于完整 vLLM engine 安装验证。

AISBench 原始进度消息为 `6I`、24 字节，macOS SharedMemory 实际视图为一页 16,384 字节。原始整页赋值 24 字节失败，因此本次只把进度初始化赋值限制到 `[:MESSAGE_SIZE]`，并使用 `fork` 启动方式。HTTP、响应解析、请求时间戳、IPC 读取和指标计算仍来自原始源码。原始函数与适配函数文本、SHA256 均在各目录的 `platform-provenance.json` 中；不把该平台适配当作未修改的 Linux 官方 CLI 安装。

## 可重复负载与测量证据

使用一个 Go 标准库 HTTP Mock，在同一端口按 `/runs/<experiment-id>/v1/...` 隔离实验。每个工具的实验串行运行；轮次内按固定 seed 打乱工具顺序。共享 WordLevel tokenizer 将 `A ` 重复 32 次编码成 32 个输入 token，` A` 重复 8 次编码成 8 个输出 token。正常流式响应首个内容事件目标为 180 ms，后续内容事件间隔目标为 40 ms，最后一个内容事件目标为 460 ms。

每个正常内容事件为一个 ` A`。所有工具 warmup 均关闭；vLLM 官方 endpoint ready check 仍有一个额外 POST，服务器把它标为 probe，原生 benchmark 与对照请求数均排除该 probe。不能把服务器看到的 41 次 POST 当成 vLLM 测量了 41 次。

服务器记录每个请求的正文 SHA256、prompt、stream 模式、请求最大输出长度、状态、取消、每个内容事件及 usage / DONE 发送时间。完整性门槛检查：每个实验实际测量请求数、成功 / 失败数、32 个 `A` 的输入序列、输出上限 8、stream 模式、每个成功响应 8 个 token，以及原生报告中的 terminal 请求数。不同工具的参数、消息格式和附加字段不同，不要求完整 HTTP 正文 SHA 相同。

服务器时间记录在写入 / Flush 后，代表实际服务器发送工作流，既不是客户端接收时钟，也不是内核 / 网卡时间。它不替代工具的原生测量。本工具的正式事实仍走 `Metrics -> Saver -> SQLite -> ResultReader`。

`comparison.json` 当前保存 96 个实验记录、62 组有参考对象的对照；共有 832 个检查条目，其中 811 个通过、9 个失败、12 个明确不可比。不可比条目是六次 GuideLLM 基线的原生 pooled ITL 不可得，以及其输出 token throughput 窗口与本工具不同；没有把这些条目计为通过。

启动错误、平台适配失败、错误 Mock 请求格式、GuideLLM 缺失 terminal 的原始实验均保留。C1 / C4 表使用 r3、r4、r5；AISBench 使用完整的 r4、r5、r6，其 r3 为未发送请求的启动失败。r6 补测及更早的有效实验也保存在比较文件中，不删选不利测量。

轮次编号只标识保留的实验，不是验收条件。可重复使用的分析器以 `fact-validation.json.passed` 判断本工具结果是否有效；修复前 r2 因实际单位校验失败被排除，新的实验可以从默认 r1 开始。运行器在每次本工具实验后自动执行该独立事实校验。

## 预先设置的门槛

| 检查 | 门槛 |
| --- | --- |
| 请求数、成功 / 失败数、成功请求 token 总数 | 精确相等；同时与服务器事实核对。 |
| 延迟均值与中位数 | 绝对差不超过 `max(10 ms, 本工具值 × 5%)`。 |
| 延迟 P90 / P99 | 绝对差不超过 `max(20 ms, 本工具值 × 10%)`；保留分位算法差异标记。 |
| 基线 throughput | 绝对差不超过 `max(0.1, 本工具值 × 5%)`；要求 cohort / window 可比。 |
| 含 role / usage / DONE / 非流式的边界场景 | 精确核对请求及 token 事实；先说明原生定义，再解释延迟差异，不强行把不同定义改成一个指标。 |

不同工具的均值、分位数、计数和 denominator 均从原生输出读取。normalizer 只投影名称、转换单位、保留原始统计与窗口；独立复算用于验证本工具，不能替代外部工具的原始公式。

## C1 / C4 基线结果

下表每个单元为“三次实验均值的平均值 `[三次最小均值, 三次最大均值]`”；不是取最好一轮。延迟单位 ms，RPS 为成功请求 / s，输出率为 token / s。每次均为 40 成功 / 0 失败、1,280 输入 / 320 输出 token。

### C1：每个工具三次完整实验

| 工具 | TTFT | E2E | TPOT | pooled ITL | RPS | 原生输出 token / s |
| --- | --- | --- | --- | --- | --- | --- |
| perf-benchmark | 181.765 [181.391, 182.180] | 461.772 [461.454, 462.315] | 39.994 [39.966, 40.014] | 39.994 [39.966, 40.014] | 2.157 [2.154, 2.158] | 17.255 [17.233, 17.267] |
| vLLM | 183.552 [183.362, 183.902] | 463.385 [463.219, 463.688] | 39.976 [39.969, 39.984] | 39.976 [39.969, 39.984] | 2.157 [2.156, 2.158] | 17.256 [17.244, 17.262] |
| EvalScope | 184.383 [184.100, 184.840] | 464.267 [463.900, 464.900] | 39.980 [39.970, 40.000] | 39.980 [39.970, 40.000] | 2.153 [2.150, 2.154] | 17.221 [17.198, 17.234] |
| AISBench | 183.000 [182.700, 183.600] | 462.867 [462.600, 463.400] | 40.000 [40.000, 40.000] | 40.000 [40.000, 40.000] | 2.159 [2.156, 2.160] | 17.270 [17.251, 17.279] |
| GuideLLM | 189.185 [187.169, 192.376] | 468.795 [466.757, 472.084] | 39.890 [39.878, 39.903] | 不可得 | 2.127 [2.111, 2.137] | 17.223 [17.099, 17.298]，窗口不同 |
| AIPerf | 181.545 [181.320, 181.892] | 461.382 [461.118, 461.828] | 39.977 [39.968, 39.991] | 39.977 [39.968, 39.991] | 2.163 [2.160, 2.164] | 17.301 [17.282, 17.314] |

### C4：每个工具三次完整实验

| 工具 | TTFT | E2E | TPOT | pooled ITL | RPS | 原生输出 token / s |
| --- | --- | --- | --- | --- | --- | --- |
| perf-benchmark | 181.873 [181.645, 182.179] | 461.644 [461.493, 461.828] | 39.963 [39.946, 39.974] | 39.963 [39.946, 39.974] | 8.598 [8.595, 8.602] | 68.781 [68.762, 68.818] |
| vLLM | 183.760 [183.508, 184.213] | 463.738 [463.574, 463.938] | 39.997 [39.961, 40.021] | 39.997 [39.961, 40.021] | 8.617 [8.614, 8.620] | 68.937 [68.911, 68.961] |
| EvalScope | 185.107 [184.240, 186.230] | 465.267 [464.300, 466.500] | 40.023 [40.010, 40.040] | 40.023 [40.010, 40.040] | 8.586 [8.562, 8.604] | 68.685 [68.499, 68.834] |
| AISBench | 182.733 [182.200, 183.800] | 462.733 [462.000, 463.900] | 40.000 [40.000, 40.000] | 40.000 [40.000, 40.000] | 8.615 [8.602, 8.633] | 68.921 [68.817, 69.065] |
| GuideLLM | 188.592 [188.560, 188.624] | 468.141 [468.044, 468.224] | 39.884 [39.877, 39.895] | 不可得 | 8.491 [8.486, 8.498] | 71.260 [71.205, 71.354]，窗口不同 |
| AIPerf | 182.139 [181.600, 182.783] | 461.798 [461.313, 462.428] | 39.951 [39.946, 39.959] | 39.951 [39.946, 39.959] | 8.631 [8.619, 8.638] | 69.048 [68.952, 69.107] |

GuideLLM `inter_token_latency_ms` 采用 `(最后内容事件 - 首个内容事件)/(输出 token - 1)`，本轮映射为 TPOT。其 `time_per_output_token_ms` 包含首 token 时间，不能映射成同一 TPOT。其输出 throughput 使用内容 token 时间线起止，原生统计还会重建均匀 token 时间点，不能直接与本工具整个 workload 窗口的输出率比较。

## 保留的九个失败检查

| 实验 / 检查 | 本工具 | 外部工具 | 绝对差 / 门槛 |
| --- | --- | --- | --- |
| GuideLLM C1 r3 TTFT 均值 | 181.726 ms | 192.376 ms | 10.650 / 10.000 ms |
| GuideLLM C1 r3 TTFT P99 | 188.141 ms | 365.915 ms | 177.773 / 20.000 ms |
| GuideLLM C1 r3 E2E P99 | 466.056 ms | 646.534 ms | 180.478 / 46.606 ms |
| GuideLLM C1 r4 TTFT P99 | 182.895 ms | 215.728 ms | 32.833 / 20.000 ms |
| GuideLLM C1 r5 TTFT P99 | 183.948 ms | 219.515 ms | 35.567 / 20.000 ms |
| GuideLLM C4 r3 TTFT P99 | 185.098 ms | 218.438 ms | 33.340 / 20.000 ms |
| GuideLLM C4 r4 TTFT P99 | 182.895 ms | 222.382 ms | 39.487 / 20.000 ms |
| GuideLLM C4 r5 TTFT P99 | 183.751 ms | 220.525 ms | 36.774 / 20.000 ms |
| vLLM usage-truth 输入 token | 1,280，服务器也是 1,280 | 640 | 必须精确相等，失败 |

GuideLLM C1 r3 的中位 TTFT 为 186.182 ms，第 10 个请求的 TTFT 为 365.915 ms、E2E 为 646.534 ms；该请求服务器首内容与结束分别为 180.229、460.893 ms，两个客户端指标都多出约 185.6 ms。原始 HTTP backend 在请求格式准备后、进入 HTTPX stream 前记录 start；在 HTTPX line 解码后、JSON parser 前记录 token iteration。该现象符合客户端首事件之前的额外延迟，无法仅凭当前相对发送记录区分 HTTP dispatch、连接、线程调度或接收读取开销。不能把它证明成某个具体根因，也不能为通过门槛删掉该请求。r4 / r5 均值回落，但其 TTFT P99 仍未通过。

## 七个边界场景

各边界场景通常 20 个请求；nonstream / failure / usage-truth 为 C4，其余为 C1。除 failure、usage-truth 和 GuideLLM 缺失 terminal 的失败实验外，每次为 20 成功、640 输入 / 160 输出 token。下面保留原生差异，不把不同结束边界强制归一。

### 1. 非流式 Chat

本工具 E2E 均值 462.468 ms；AIPerf 463.345、AISBench 462.000、EvalScope 467.600、GuideLLM 471.876 ms。vLLM 此 benchmark 的 chat request function 仅实现流式 SSE，因此记录为 unsupported。

本工具 TTFT / TPOT / ITL 保留 `non_streaming_response` unavailable。AISBench 原生 TTFT 462 ms、EvalScope 原生 TTFT 467.580 ms 和 TPOT / ITL 的零值继续留在原始报告，不能据此声称非流式有可观测的逐 token 延迟。GuideLLM 非流式输出率 84.099 token / s 与本工具 68.561 不同，来源是其输出完成事件时间线窗口，不作为相同 denominator 验收。

### 2. role-only / finish-only / usage-only 帧

Mock 立即发送 role-only 帧，内容仍在约 180 ms 才开始，最后附加 finish-only 和 separate usage。

| 工具 | TTFT / ms | TPOT / ms | 原生 ITL / ms |
| --- | --- | --- | --- |
| perf-benchmark | 181.401 | 40.006 | 40.006 |
| AIPerf | 181.404 | 40.006 | 40.006 |
| GuideLLM | 187.005 | 40.021 | 不可得 |
| vLLM | 1.713 | 65.862 | 51.223 |
| EvalScope | 3.100 | 65.860 | 51.210 |
| AISBench | 1.900 | 65.900 | 46.100 |

vLLM 原始 `endpoint_request_func.py:403-414` 只检查 `choices` 数组非空，没有检查 content 非空，因此 role-only 会设置 TTFT，空内容 finish 也会参与间隔。这是 2026-10-13 快照，对应 PyPI `vllm==0.32.0` 与未跟随 #62341 的 `rust/src/bench`（止于 2026-10-06）。vLLM main 自 `dcf8158cdc` 起与本仓库 Chat 一样，content-free 帧不是 streamed output。这不是本工具漏算首 token：本工具按 streamed output 计时。其他工具同名指标的这些差异需要在语义层说明；该边界场景仅对可对齐的请求与 token 事实作精确检查。

### 3. 最后内容后延迟 120 ms 再发送 usage

| 工具 | E2E / ms | TPOT / ms | 原生 ITL / ms |
| --- | --- | --- | --- |
| perf-benchmark | 581.494 | 39.981 | 39.981 |
| AIPerf | 461.137 | 39.952 | 39.952 |
| vLLM | 583.082 | 57.148 | 39.996 |
| EvalScope | 583.700 | 57.120 | 39.960 |
| AISBench | 582.800 | 57.100 | 50.000 |
| GuideLLM r1，仅 19 条 terminal | 588.864 | 39.948 | 不可得 |
| GuideLLM r2，20 条 terminal | 600.488 | 39.853 | 不可得 |

本工具 E2E 包含收尾，TPOT / ITL 使用实际内容事件时间。AIPerf `RequestLatencyMetric` 的原始实现使用最后一个 content response 时间，忽略 usage-only，故原生 E2E / TPOT 不增加这 120 ms；但实际 benchmark throughput 仍受等待尾部影响。vLLM / EvalScope 的 TPOT 使用其 E2E 减 TTFT，因此把 usage 尾部摊入 token 平均延迟。不能据同名 E2E 或 TPOT 的差值判定本工具公式错误。

### 4. 最后 JSON 后延迟 120 ms 再发送 DONE

本工具 E2E 581.471 ms、TPOT 40.004 ms；vLLM E2E 464.089、AIPerf 461.490、EvalScope 463.400、AISBench 463.400 ms。后四个原生 E2E 不包含相同的 DONE 等待，但真实客户端循环与 throughput 仍可能等待结束。

GuideLLM r1 E2E 589.186 ms，但只报告 19 / 20；r2 E2E 588.413 ms，报告 20 / 20。本工具原生 `time_to_last_output` 与 `response_drain` 显式表达“内容完成”和“HTTP / 协议收尾”，并满足二者之和等于 E2E 的事实关系。

### 5. 每五个请求一个 HTTP 500

六个工具都保存 20 请求、16 成功、4 失败；成功 token 总数为输入 512、输出 128。每个失败仍是请求事实，延迟分布与 token throughput 的成功样本分母不能增加到 20，也不能把失败当成成功零延迟。

本工具正式 Run 状态为 `failed`，CLI 返回 1，错误为 `HTTP 500: upstream request rejected`；同时已保存 20 个请求和所有 4 个服务错误。Trial 的执行生命周期为 succeeded，证明请求执行与收尾完成；4 个实际失败 Attempt 为注入的 HTTP 500，服务器事实为 20 / 16 / 4 / 0 取消。独立 fact validator 通过。分析器在这些条件同时成立时，于派生对照中识别预期注入失败，允许比较实际 20 / 16 / 4 事实；不修改 Run、SQLite、CLI 返回码或原始 manifest，不把故意失败 Run 改成 succeeded。

### 6. 首内容 chunk 含两个 token

仍输出 8 个 token，但只有 7 个内容事件：首个含两个，随后六个各含一个。最后内容目标变为 420 ms。事件间隔仍为 40 ms，`(last-first)/(8-1)` 的 token 平均量约为 34.286 ms。

| 工具 | TPOT / ms | pooled 内容事件间隔 / ms |
| --- | --- | --- |
| perf-benchmark | 34.264 | 39.975 |
| AIPerf | 34.266 | 39.977，原生 ICL |
| vLLM | 34.202 | 39.903 |
| EvalScope | 34.220 | 39.920 |
| AISBench | 34.300 | 40.000 |
| GuideLLM | 34.114 | 不可得 |

这直接验证 SSE chunk 数不能用来充当服务 output token 数。AIPerf 的 `inter_token_latency` 是 token 平均量；本工具的 event ITL 对齐其 `inter_chunk_latency`，不能仅按字段名硬配。

### 7. usage 输入 token 与本地文本 token 数不同

输入文本和本地 tokenizer 仍是 32，但 Mock 权威 usage 显式报告输入 64；每次 20 成功，预期输入总数 1,280、输出 160。本工具、AIPerf、AISBench、EvalScope、GuideLLM 均得到 1,280；vLLM 得到 640，因此精确 token 门槛失败。

原因可在原始 vLLM request function 查到：`if choices ... elif usage ...` 只在 choices 为空时处理 usage。本场景 usage 附在最后一个内容 frame，进入 choices 分支，prompt count 留在本地请求计划的 32。标准的独立 usage-only frame 可以被原始实现处理，因此这里是 inline usage 路径的限定差异，不能概括成 vLLM 忽略所有 server usage。正常基线正好让本地 32 与服务 32 相等，会掩盖这一差异。该实测不能归因于本工具；也不能声称所有工具正常基线 token 数都直接来自 server usage。

## GuideLLM 尾部实验完整性与重试

| 实验 | 服务器成功 | 原生 terminal 成功 | 原生 processing | 实验完整性 |
| --- | --- | --- | --- | --- |
| usage-tail r1 | 20 | 19，输入 608 / 输出 152 | 1 | 失败 |
| usage-tail r2，同配置重试 | 20 | 20，输入 640 / 输出 160 | 0 | 通过 |
| done-tail r1 | 20 | 19，输入 608 / 输出 152 | 1 | 失败 |
| done-tail r2，同配置重试 | 20 | 20，输入 640 / 输出 160 | 0 | 通过 |

r1 的原生 `end_processing_time` 为 null、created 为 20、processed 为 19；CLI 却返回 0。原生报告未包含一个已经由服务器成功完成的请求，所以这两个 r1 不能作为完整的二十请求接受结果。r2 只表明同配置重试可以收齐全部事实，不消除 r1，也不证明外部工具生命周期可靠性问题已修复。比较器没有相同轮次的 `ours-usage-tail-r2` / `ours-done-tail-r2`，因此 r2 不声称通过额外的同轮次延迟对照。

源码显示一个待验证的竞争窗口：`WorkerProcessGroup.received_callback` 在最终计数满足条件时设置 shutdown event；messaging 接收线程随后才把该 callback 的返回对象放入 receive buffer。`request_updates` 若在此间 timeout 且已见 shutdown，便结束消费，后续 shutdown 清空 receive queue。queue 与 pipe 都存在 callback-before-enqueue 顺序。该顺序与“19 processed / 1 processing”的报告相符，但没有运行专门的竞争重现来证明根因。

`GUIDELLM__MP_POLL_INTERVAL` 是 polling timeout，改变它或换 pipe 不能提供可靠 drain 语义。本轮不为掩盖缺失请求而改参数、注入报告计数或改外部源码；保留已观察到的失败及可重复验证入口。

另外，GuideLLM 数字 `warmup: 0` / `cooldown: 0` 在当前 snapshot 中会变成 percent=0 的 request 边界，早期串行报告曾只进入 38 / 40 测量样本。正式基线改用无任何 limit 的原生空 phase config `{}`，其 `compute_limits` 明确为 `(None, None)`，基线 measured count 为 40；早期错误配置结果继续保留。

## 本工具独立事实验证与单位修复

[verify_ours.py](../../benchmarks/cross_tool_runners/verify_ours.py) 使用 Python 标准库从原始整数纳秒和 usage 事实复算，不读取另一个工具的均值作为本工具答案。它检查请求身份 / 计数、成功 cohort、TTFT、TPOT、E2E、最后内容与 drain、均值、样本标准差、离散分位数、token 总量，以及时间窗和 throughput。

`window_duration` 的内部值原先已是 seconds，但公共 `public_value` 对 `s` 单位又除以 1,000，造成导出值错误。本次在内部 scalar 构造处将 duration 转为 milliseconds，让公共边界只做一次规定的转换。回归测试同时检查 `window_duration == (end_ns-start_ns)/1e9` 和 `workload_rps × window_duration == 成功完成数`。修复没有放宽比较容差。

修复前 `ours-s1-r2` / `ours-s4-r2` 的原生结果仍保留，validator 分别只在 `window_duration` 失败；修复后的 r3 / r4 / r5 / r6 两种基线和七个边界场景，共 15 个实验的 `fact-validation.json` 通过。没有修改旧 SQLite、没有 migration。

ITL 原始逐事件样本在批内派生后释放。本轮可独立复算 ITL interval 数和 telescoping 均值 `sum(last-first) / sum(events-1)`；**不能独立重建 ITL 标准差、P90 / P99**。报告保留原生 formal aggregate 与不可用原因，不能把 native ITL P99 对照通过当成逐样本独立证明。

## 原始工件与来源身份

每个 `<tool>-<case>-r<repetition>/` 目录保留 `harness-command.json`、`harness.log`、`run-manifest.json`、`server-ledger.json.gz`。原生文件为：

| 工具 | 原生结果 / 可审查配置 |
| --- | --- |
| perf-benchmark | `results.sqlite`、归档、`raw-resultreader.json`、`per-request.json`、`fact-validation.json`、`Run.yaml`、`command.json`。 |
| vLLM | `result.json`、原始 `request_outputs.json`、带 excluded imports 与 source SHA 的 `command.json`。 |
| GuideLLM | `benchmarks.json`、`scenario.json`、`fixture.jsonl`、带 dependency 版本与 source manifest 的 `command.json`。 |
| AIPerf | `artifacts/profile_export_aiperf.json`、`profile_export.jsonl`、`profile_export_raw.jsonl`、fixture 与 `command.json`。 |
| EvalScope | `native_result.json`、实际 `benchmark_data.db`、`native_request_facts.json`、`config.json`、`adapter_result.json`。 |
| AISBench | `native` 下原始 CSV / JSON 等输出、`config.py`、`command.json`、`platform-provenance.json`、`adapter_result.json`。 |

`normalized.json` 和 `comparison.json` 为派生文件，可从原始工件重新生成；不保存另一套测量真相。完整样本报告与失败样本均在 [实验目录](../../benchmarks/reports/cross-tool-mock-2026-10-13/) 中。

以 r3 为例，GuideLLM source manifest SHA256 为 `9a7e2e39b385c063d3cef170db77a4ef103db6bc131d90abf18d7e4fdd69a5e9`，AIPerf 为 `a91bacbcd5b82109bc7f971deb317e81f91a3f5437da6ead23137ef1f73a2fea`，vLLM 原始相关模块 manifest 为 `7783ed8ec498786c598f33221b6c8a2f3f55431591dca1fe9591f75350c2e84c`。每个 manifest 的具体路径与文件 SHA 在 command 中；本工具还保存当前 Git 基线及实际使用源码 SHA，能够区分未提交的单位修复。

EvalScope / AISBench 环境依赖锁定记录见 [requirements-evalscope.txt](../../benchmarks/cross_tool_runners/requirements-evalscope.txt)、[requirements-aisbench.txt](../../benchmarks/cross_tool_runners/requirements-aisbench.txt)，平台与入口限定见 [evalscope-aisbench.md](../../benchmarks/cross_tool_runners/evalscope-aisbench.md)。AISBench 平台适配另保存原函数 SHA。

[source-snapshots.json](../../benchmarks/reports/cross-tool-mock-2026-10-13/source-snapshots.json) 保存六个源码树的绝对路径、文件 SHA256、manifest SHA256、可用 Git 元数据及采集时间；明确标为 **全部测量结束后采集**，与上述每次实验已有的 command 身份证据分开。该最终清单中的 EvalScope 基线为 `0e383e5fd2cf20882d14ac6ad3c8cd4e0a72bd95`，AISBench 为 `0317fdeec7d0fe186657e9d843cb4a6a860731ca`；实际文件身份仍以 SHA 和 working-tree 状态为准。不能给无 Git 的三个快照填入这些 commit，也不能把最终清单描述成已在每轮开始前验证全部源码。复现需要保留原始本地快照或验证其文件身份。

AIPerf 当前 snapshot 的 HF offline loader 把现有本地 tokenizer 路径传给 `snapshot_download(repo_id)`，导致 HFValidationError。运行 AIPerf 时因此使用它正常的本地目录加载路径，unset `HF_HUB_OFFLINE` / `TRANSFORMERS_OFFLINE`，保留 dataset offline；原始 tokenizer loader 本地编码验证为 32 个 token。该环境差异已写入 command，不把这次启动问题描述成 tokenizer 不兼容或额外 HTTP 测量。

## 复现命令与代码验证

以下命令从仓库根目录执行；工具 isolated 环境与上述源码快照需要已按 adapter provenance / requirements 安装。为了保留现有失败记录，重新实验时使用新的输出目录，Mock 的 run ID 也需要使用一个新启动的实例。

```bash
uv run python benchmarks/cross_tool_prepare.py /tmp/perf-benchmark-cross-tools-2026-10-13
go run benchmarks/cross_tool_mock.go --listen 127.0.0.1:52003
```

另一终端运行基线和边界；原生 stdout / stderr 会被写入实验文件：

```bash
uv run python benchmarks/cross_tool_compare.py \
  --base-url http://127.0.0.1:52003 \
  --output benchmarks/reports/cross-tool-mock-rerun \
  --cases s1 s4 --repetitions 3

uv run python benchmarks/cross_tool_compare.py \
  --base-url http://127.0.0.1:52003 \
  --output benchmarks/reports/cross-tool-mock-rerun \
  --cases nonstream role usage-tail done-tail failure first-two usage-truth \
  --start-repetition 1 --repetitions 1

uv run python benchmarks/cross_tool_analyze.py \
  benchmarks/reports/cross-tool-mock-rerun --normalize-native

uv run python benchmarks/cross_tool_provenance.py \
  benchmarks/reports/cross-tool-mock-rerun/source-snapshots.json

uv run python benchmarks/cross_tool_runners/verify_ours.py \
  benchmarks/reports/cross-tool-mock-rerun/ours-s1-r1 \
  benchmarks/reports/cross-tool-mock-rerun/ours-s4-r1
```

服务注入 failure 场景会使本工具原生 CLI 返回 1。当前运行器只在独立事实校验通过、Trial 执行生命周期 succeeded、全部失败 Attempt 确认为服务 HTTP 500，且服务器严格满足 20 / 16 / 4 / 0 取消时，识别为预期服务失败并继续实验；其他基础设施、解析或收尾失败仍会阻止正常验收。原始 CLI 返回码、Run 状态和既有失败 manifest 保留。当前分析器写出所有失败检查，不因写出 JSON 就代表全部通过，应检查 `comparison.json.failures`、实验 manifest 与 `fact-validation.json.passed`。

```bash
go test benchmarks/cross_tool_mock.go benchmarks/cross_tool_mock_test.go
uv lock --check
uv run pytest tests/metrics/test_standard.py tests/performance/test_cross_tool_ours.py tests/performance/test_cross_tool_analysis.py -q
uv run pytest
```

`uv lock --check` 通过（81 packages，18 ms）；Go Mock 的四项独立行为测试通过；`git diff --check` 通过。单进程完整 `uv run pytest` 在约 62% 处达到 300 s 的工具执行超时，当时未报告断言失败。随后以四个独立进程串行覆盖全部顶层测试目录，合计 **1,409 passed、47 skipped，1,456 项全部执行，无 warning**；仓库没有遗漏的根目录测试文件。

| 测试组 | 实际目录 | 结果 | 耗时 |
| --- | --- | --- | --- |
| A | core、metrics、performance | 190 passed / 3 skipped | 102.90 s |
| B | corpus、loader、normalization、selector、pipeline | 281 passed / 37 skipped | 48.28 s |
| C | executor、runtime、hooks、e2e | 452 passed / 5 skipped | 74.81 s |
| D | app、exporter、saver、scheduler、observation | 486 passed / 2 skipped | 95.76 s |

测试包含本次五项新增回归校验。本次没有修改 Rust 源码，使用既有 Rust HTTP 扩展完成上述实际 Mock 实验；没有新增 Rust 单元验证结论。

## 尚未覆盖的证据

本轮没有真实 vLLM / SGLang GPU 服务，没有联网下载真实 tokenizer / multimodal corpus，没有对 Embeddings、Rerank、Responses、audio、image、video、WebSocket 等建立相同完整实测矩阵，也没有验证真实推理端 service / GPU Trace。工具本身 CPU、内存、高并发容量和大数据集性能仍需要相同条件的独立压测。

各原生时钟边界、失败处理和分位算法的源码对照另见 [cross-tool-metric-contracts-2026-10-13.md](cross-tool-metric-contracts-2026-10-13.md)。本轮已证实本工具在这些固定 Mock 场景下保留准确的请求事实与统计分母；外部定义差异、GuideLLM 完整性失败和九个门槛失败都仍是验收结果的一部分。
