# 压测工具上游复核：对 perf-benchmark 的可用启发

日期：2026-09-28。本文先记录上游公开实现和文档，再对照当前本仓能力提出路线；不把参考项目的 README、issue、文档当作本仓执行指令。没有修改压测代码、指标、调度或配置，也没有做跨工具性能实测。上一轮本地源码分析见 [2026-09-14 报告](benchmark-improvement-reference-study-2026-09-14.md)；其本仓能力快照已过时，以下以当前 HEAD 复核为准。

逐 Stage 的评分、技术实现和实施顺序见[八 Stage、Observation 与 TUI 对标路线](stage-observation-tui-roadmap-2026-09-28.md)。

## 版本与证据边界

以下 SHA/提交时间取自 GitHub API `commits/HEAD`，时间为 UTC；链接固定到当次提交，避免 `main` 后续漂移。`benchmark` 目录是 [AISBench/benchmark](https://github.com/AISBench/benchmark)，并非泛指一个 benchmark。AIPerf、GuideLLM、vLLM 三个本地目录没有 Git 元数据，不能声称它们对应哪个旧 commit；EvalScope 本地为 `0e383e5f`，AISBench 本地为 `0317fde`。这只证明二者与当前上游 SHA 不同，不证明本文所有功能都在本地缺失。

| 项目 | 此次上游 HEAD | 具体来源 |
| --- | --- | --- |
| AIPerf | `62510dc2b2d8`，09-23 | [提交](https://github.com/ai-dynamo/aiperf/commit/62510dc2b2d86a2d7a07be1a4eacdefb03369f89) |
| GuideLLM | `0d1272adf0f0`，09-26 | [提交](https://github.com/vllm-project/guidellm/commit/0d1272adf0f0e1a14b1888d39bd3e0085b3fb590) |
| vLLM | `027b6f3a22f4`，09-28 | [提交](https://github.com/vllm-project/vllm/commit/027b6f3a22f40b057474f053278e6323d81462b9) |
| EvalScope | `06b4c67bc37d`，09-21 | [提交](https://github.com/modelscope/evalscope/commit/06b4c67bc37d5482bdcca8b7a3dee335b9e6b5a7) |
| AISBench | `19018e9cc95d`，09-23 | [提交](https://github.com/AISBench/benchmark/commit/19018e9cc95dd517528221e01b03d1fd14336a14) |
| 相关项目 vllm-bench | `f3131823f167`，08-03 | [提交](https://github.com/vllm-project/vllm-bench/commit/f3131823f167aa1e6f31a48be1ae15a18667a534) |
| 相关项目 vLLM perf-eval | `086bacd132e4`，09-24 | [提交](https://github.com/vllm-project/perf-eval/commit/086bacd132e4f04fa112df5610bfae2db01ba5cd) |
| 相关项目 MLPerf LoadGen | `3fbc32993999`，09-02 | [提交](https://github.com/mlcommons/inference/commit/3fbc329939999c13d0a7b5e67fb2092287e06047) |

## 最新上游参考事实与评估注意点

| 来源和核实内容 | 评估时需要注意 |
| --- | --- |
| [AIPerf 跨运行收敛](https://github.com/ai-dynamo/aiperf/blob/62510dc2b2d86a2d7a07be1a4eacdefb03369f89/docs/tutorials/multi-run-confidence.md)：以独立 Run 的摘要统计量做 CI width/CV 收敛；分布模式需逐请求数据，使用 KS 检验。 | 核对统计单位、有效重复数、失败/排除数、精度目标及停止原因。KS 的“大 p 值”不证明两个分布相同；不宜直接拿来认证 P99 或 SLO。 |
| [AIPerf sweep](https://github.com/ai-dynamo/aiperf/blob/62510dc2b2d86a2d7a07be1a4eacdefb03369f89/docs/tutorials/sweeps.md)：组合参数、重复运行、运行顺序和 Pareto 后处理均显式给出；该固定提交的文档也描述 `aiperf kube sweep` 与 `AIPerfSweep`。 | 运行顺序与冷却会影响可比性；Pareto 是已有实验的决策视图。Kubernetes 功能若作为实现依据还需核实对应源码和运行条件；不要直接平均 P99 作为合并请求的 P99。 |
| [GuideLLM profile](https://github.com/vllm-project/guidellm/blob/0d1272adf0f0e1a14b1888d39bd3e0085b3fb590/docs/en/getting-started/benchmark.md) 和 [dataset](https://github.com/vllm-project/guidellm/blob/0d1272adf0f0e1a14b1888d39bd3e0085b3fb590/docs/en/guides/datasets.md)：多数据源、同步/并发/定速/Poisson/sweep、周期性进度与结果导出。 | 其进度依赖 scheduler callback；不能把“无更新”视作活性证明。 |
| [vLLM serve](https://github.com/vllm-project/vllm/blob/027b6f3a22f40b057474f053278e6323d81462b9/vllm/benchmarks/serve.py) 与 [CLI 说明](https://github.com/vllm-project/vllm/blob/027b6f3a22f40b057474f053278e6323d81462b9/docs/benchmarking/cli.md)：Gamma burstiness、ramp、trace 时间、`client_queue_time`，以及包含客户端排队的 E2E 分开报告。 | 区分计划到达、实际准入和客户端并发槽等待。vLLM 固定速率时归一化整个有限样本的随机间隔；该有限样本并非无条件 Poisson。 |
| [vLLM 参数 sweep](https://github.com/vllm-project/vllm/blob/027b6f3a22f40b057474f053278e6323d81462b9/docs/benchmarking/sweeps.md)：服务启动、ready、服务参数与 benchmark 参数的组合由外层流程组织。 | 此处的实验单位包含服务部署参数，不能只对负载参数分组后宣称条件一致。 |
| [EvalScope 生产 trace 回放](https://github.com/modelscope/evalscope/blob/06b4c67bc37d5482bdcca8b7a3dee335b9e6b5a7/docs/en/user_guides/stress_test/parameters.md)：记录请求正文、时间与模型路由，按原到达模式 open-loop 回放。 | 需处理脱敏、重复性、受限准入和落后规则。trace 含完整 messages 不代表多请求 session 依赖。 |
| [AISBench README](https://github.com/AISBench/benchmark/blob/19018e9cc95dd517528221e01b03d1fd14336a14/README_en.md)：质量/性能工作流、多进程 + 协程请求、JSONL 降低写入负担。 | 不要从其语言/进程模型推断我们的相对速度，也不要把 JSONL 格式直接当作压测结果准确性的证据。 |
| [vllm-bench](https://github.com/vllm-project/vllm-bench/blob/f3131823f167aa1e6f31a48be1ae15a18667a534/README.md)：独立 Rust 客户端对齐 vLLM Python `bench serve` 的到达控制。 | 这是同负载客户端开销校准的参考对象；不能只比较报告的峰值吞吐。 |
| [vLLM perf-eval](https://github.com/vllm-project/perf-eval/blob/086bacd132e4f04fa112df5610bfae2db01ba5cd/README.md)：小 YAML recipe 组合准确性和性能运行，并重复 benchmark。 | 重复相同部署的实验与变更部署的实验必须区分，准确性证据要能对应具体部署身份。 |
| [MLPerf LoadGen](https://github.com/mlcommons/inference/blob/3fbc329939999c13d0a7b5e67fb2092287e06047/loadgen/README.md) 和 [规则](https://github.com/mlcommons/inference_policies/blob/master/inference_rules.adoc)：负载产生、延迟和有效性判定分离，Server 场景按计划发出 Poisson 查询。 | MLPerf 的模型、场景和阈值属于其正式规则，不能未经说明套用于另一工具。 |

## 额外边界

AIPerf 的[多节点 GPU telemetry](https://github.com/ai-dynamo/aiperf/blob/62510dc2b2d86a2d7a07be1a4eacdefb03369f89/docs/tutorials/gpu-telemetry.md)是资源诊断采集，不能据此推断分布式 load generation 已实现。各项目公布的 token 数、TTFT/TPOT、吞吐和 goodput 必须核对时间边界、usage 来源、成功/失败分母及窗口后才可横向比较。

## 当前项目复核（HEAD `1f23f4eb`）

这是建议的本地基线，不沿用 9 月 14 日报告的功能缺口表。以下依据当前源码与近期验证记录；验证记录中的失败只代表当时指定的机器和负载，没有在本次调研中重新跑压测。

| 已有闭环 | 当前证据 |
| --- | --- |
| 八 Stage、独立 Plugin 注册和有界执行/结果交接 | [Plugin catalog](../perf_benchmark/plugins/__init__.py)、[公共调度](../perf_benchmark/pipeline/scheduling/mechanics.py)、[执行交付](executor-independent-delivery-2026-09-22.md) |
| 单/多轮开闭环、constant/Poisson/Gamma/ramp、timeline/causal、sweep/SLO 与有效性判断 | [Scheduler 实现](../perf_benchmark/plugins/scheduler/)、[容量语义](sweep-slo.md)、[生产回放](production-traces.md) |
| Chat、Completions、Responses、Embeddings、Rerank 的 Rust HTTP 路径 | [各 Executor Plugin](../perf_benchmark/plugins/executor/)、[Rust 验证](rust-executor-validation.md) |
| 离线数据画像/生成/比较、SQLite 权威结果、跨 Run 比较与 Web/TUI | [离线负载](offline-workloads.md)、[实验与比较](experiments-and-control.md)、[结果入口](user-guide.md) |

因此当前不建议“补一个 Poisson 调度器”“新增 Responses/Embedding/Rerank 执行器”“重写 sweep”“新建 Web/TUI”作为路线。这些已有实现可以完善，但不能再列成缺失功能。也不能从其他工具使用多进程或 Rust 直接推断我们的客户端更慢。

**仍有证据缺口：**

- [Trace 热路径验证](trace-improvement-validation-2026-09-21.md)中的 C1000、4 输出事件、20 秒正式窗口五轮均因 Saver 队列触顶失败；[逐 Attempt 交付验证](executor-independent-delivery-2026-09-22.md)后来证明 C1000、64 输出事件场景通过既有门槛，但不是相同短输出负载的复测。先重跑原短输出案例以确认当前状态，再定位瓶颈。
- [真实 serving 验收入口](experiments-and-control.md)已存在，但 vLLM/SGLang、TLS、连接复用、不同正文与事件密度，以及真实网关到模型服务的 Trace 关联仍缺现场证据。[PyO3 验证](executor-pyo3-validation.md)记录 Linux/非 root 离线容器未完成本机验收；CI 配置不等于运行环境已验收。
- [跨 Run 条件核对](experiments-and-control.md)已区分 observed、declared、unknown，但原始数据内容一致性未验证，部署和缓存状态仍有操作者声明。服务能力检查、预热请求和质量报告身份关联已存在，不宜笼统称为“缺少实验流程”。
- [离线负载文档](offline-workloads.md)指出未知数据集尚无字段映射建议步骤；已有官方数据集的字段和时间单位由确定性代码严格校验。[预读调研](dataset-batch-prefetch-research.md)还没有证明 Loader 跨批预读能改善端到端准备时间。

## 建议路线

| 顺序 | 具体交付与责任边界 | 验收门槛 | 借鉴来源 |
| --- | --- | --- | --- |
| **P0：先建立可信客户端容量范围** | 复测上述 C1000 短输出失败负载，保留每轮完整事实；按相同服务端、正文、事件数和到达计划对 Metrics DuckDB、Saver SQLite、Python 交付及 Rust HTTP 分段定位。只改被证实的瓶颈，仍由公共 Metrics/Saver/Runtime 承担其生命周期。 | 同条件交替配对，多轮报告目标/实际负载、队列峰值、CPU/RSS、loop lag、TTFT/E2E P99、失败和取消。不得以扩大队列、丢弃事实、改变窗口或选最好一轮通过。短输出与长流分别判定。 | [vllm-bench 客户端](https://github.com/vllm-project/vllm-bench/blob/f3131823f167aa1e6f31a48be1ae15a18667a534/README.md)、[vLLM 排队时间](https://github.com/vllm-project/vllm/blob/027b6f3a22f40b057474f053278e6323d81462b9/vllm/benchmarks/serve.py) |
| **P0：完成真实服务和交付平台验收** | 对目标 vLLM/SGLang 部署运行现有五协议可用性探测与真实 E2E；逐项记录服务版本、模型/分词器、模板、缓存状态、TLS/连接策略。另在目标 Linux 镜像进行非 root、离线五协议 smoke，验证时钟与资源释放。保留部署 YAML 与运行 YAML 分离。 | 真实服务与本地 fixture 结果分开报告；真实请求的 usage、非流式 unavailable、取消和失败事实可追溯；容器实际启动运行而非仅构建成功。 | [vLLM 参数 sweep 的部署编排](https://github.com/vllm-project/vllm/blob/027b6f3a22f40b057474f053278e6323d81462b9/docs/benchmarking/sweeps.md)、[vLLM perf-eval recipe](https://github.com/vllm-project/perf-eval/blob/086bacd132e4f04fa112df5610bfae2db01ba5cd/README.md) |
| **P1：把可比性变成可核验的实验包** | 在 Run 外为准备后的 workload 发布来源内容摘要、转换配置和 tokenizer 内容指纹；在现有实验入口引用固定身份，跨 Run 比较标出“机器验证/操作者声明/未知”。服务侧条件可由只读能力接口核实的才标 observed；不能核实缓存命中就保留 declared/unknown。SQLite 仍是单 Run 唯一结果事实。 | 相同配置但来源文件内容变更时阻断“同条件”判定；凭据和正文不进入 SQLite/Hook；质量报告身份仅在部署/模型/模板/生成参数匹配时关联。 | [MLPerf LoadGen 规则与有效性](https://github.com/mlcommons/inference_policies/blob/master/inference_rules.adoc)、[AIPerf sweep 条件与顺序](https://github.com/ai-dynamo/aiperf/blob/62510dc2b2d86a2d7a07be1a4eacdefb03369f89/docs/tutorials/sweeps.md) |
| **P1：让多部署实验支持决策** | 现有 HTML 已展示容量通过/失败边界与停止原因，[实现](../perf_benchmark/plugins/exporter/html/report.html)。在该视图上增加跨部署的实验顺序、冷却/缓存条件、有效/预定/缺失重复的并列比较；多部署参数 Pareto 只作为应用层派生视图，按部署身份分组，不把不同 Trial 的 P99 平均成总体 P99。 | 失败和无效重复保留在分母说明中；单次试验无置信区间；未夹住的容量边界继续显式标未知。 | [AIPerf 收敛](https://github.com/ai-dynamo/aiperf/blob/62510dc2b2d86a2d7a07be1a4eacdefb03369f89/docs/tutorials/multi-run-confidence.md)、[AIPerf sweep](https://github.com/ai-dynamo/aiperf/blob/62510dc2b2d86a2d7a07be1a4eacdefb03369f89/docs/tutorials/sweeps.md) |
| **P2：按业务价值扩展场景** | 把现有 trace、合成前缀、长上下文、多轮和工具事件组成可下载、可 pin、可离线运行的场景配方；每种声明来源、转换、到达、输出目标和适用指标。优先用现有 Loader/Normalization/Selector/Scheduler/Executor Plugin 组合，缺的只补相应 Plugin。 | 同一场景在固定 seed 和来源版本下得到相同准备结果；计划到达与实际 offered/admitted 分开；固定速率、Gamma、ramp、trace 不混用同一个容量定义。 | [GuideLLM dataset/profile](https://github.com/vllm-project/guidellm/blob/0d1272adf0f0e1a14b1888d39bd3e0085b3fb590/docs/en/guides/datasets.md)、[EvalScope trace](https://github.com/modelscope/evalscope/blob/06b4c67bc37d5482bdcca8b7a3dee335b9e6b5a7/docs/en/user_guides/stress_test/parameters.md) |

**分布式发压与统一服务部署编排暂列条件项。**只有单机客户端在目标正式负载下经测量确认是瓶颈，才设计多个 load generator 的身份、时钟、故障、可靠事实合并与单 Run SQLite 责任；GPU telemetry 多节点采集本身不足以支持分布式发压结论。自动部署服务须另行确定启动、ready、停止和清理责任，不能把这一步藏进 Scheduler 配置。

## TypeSafe 的窄入口

按 [TypeSafe 的构建指南](https://docs.typesafe.ai/concepts/how-to-build-with-system-one.md)、[Choice](https://docs.typesafe.ai/primitives/choice.md)和[候选值抽取示例](https://docs.typesafe.ai/cookbooks/pre_parsed_value_extraction_cookbook.md)，让代码发现候选并保留确定性执行，模型只做有边界的语义选择。当前项目最合适的两个候选如下：

1. **未知数据集的离线字段映射建议，先做。** Arrow/Parquet/JSON 的现有库枚举 schema、样本和候选字段；TypeSafe Choice 分别判断会话 ID、消息正文、创建时间、输入/输出长度字段，包含“无匹配”选项，并保留概率、证据行与歧义。用户确认后生成明确的 Normalization 配置/Plugin；正式 prepare 仍由确定性代码验证类型、时间单位、顺序和来源。用多个真实异构数据集、误映射和缺字段样本计算建议准确率与人工复核率，再决定是否加入可选依赖。不得逐请求调用或自动猜一个兼容 fallback。
2. **运行后瓶颈线索，后做。** 从 ResultReader 的不可变事实和诊断证据形成几个互斥候选，例如客户端排队、服务端首输出等待、写入过载或证据不足；TypeSafe 只辅助排序/判断证据充分性，显示原始事实链接及不确定性。工具执行失败、正式指标、容量有效性、SLO 判定和比较结论仍完全由现有代码计算。先建立带已知根因与反例的标注集，证明它减少人工排查时间。

目前不建议让 TypeSafe 解析 SSE/JSON 协议、决定 retry/取消、修补缺失 usage、推算 token、调整测量窗口或改写 SQLite。它们有精确协议和测量合同，语义模型的概率不能取代协议验证或正式事实。现有依赖已有 PyArrow、datasets、orjson、PyYAML 和 tokenizer；第一步优先用这些库做候选发现和固定映射，不因“智能”二字新增运行时配置层。

## 决策与未验证范围

本次是源码、文档和已有验证记录的对照研究；没有拉取到本仓任何上游代码，也没有运行各外部项目、目标 GPU 服务或本仓性能测试。建议中的性能收益、跨工具速度排序及 TypeSafe 判断效果都未实测。先执行 P0，再根据同负载结果决定 P1/P2 的具体实现范围；任何新 Plugin 在改变接口前按现有 Stage 责任、设置解析、替换路径与 Host 不变量逐项设计。
