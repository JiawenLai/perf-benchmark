# 八 Stage、Observation 与 TUI 对标改进路线

2026-11-05 范围更新。平台的 Nsight 采集、导入和展示集成已移除，CUDA 诊断使用独立 `nsys` 和 Nsight Systems。本文保留原调研时点的描述，当前操作见 [Observation 说明](observation.md#推理引擎接入与验证界限)。

日期：2026-09-28。本仓基线 `1f23f4eb`。上游版本、固定提交和直接来源见[上游复核](benchmark-upstream-refresh-2026-09-28.md)。这是架构和实施建议，没有改动压测代码，也没有运行新的性能对照。引用的历史失败只适用于原负载与环境，实施前须在当前 HEAD 复测。

## 评分方法与结论

“现状分”是本项目能力成熟度的定性评分：1=只有入口，2=基本闭环，3=功能闭环且有本地测试，4=边界与失效语义清楚并有专项验证，5=目标生产环境及性能范围经过重复验收。“优先度”是下一阶段投入顺序：5=阻碍可信结果或交付，4=明显改善可比性/业务可用性，3=针对证实的场景扩展，2=有条件再做，1=目前不做。两者都不是与上游项目的吞吐排名，也没有把不同维度平均成伪精确总分。

| 能力面 | 现状分 / 5 | 优先度 / 5 | 评分依据与下一步 |
| --- | ---: | ---: | --- |
| Loader | 3.5 | 4 | HF/local 文件到 Arrow 有完整 Host；来源内容身份、目标规模下准备耗时尚需核实。 |
| Normalization | 4 | 4 | 多来源严格映射、BlobStore/tokenizer 边界成熟；未知数据集接入仍靠手工分析。 |
| Selector | 3.5 | 3 | 完整 Session、长度和 trace 选择已有；代表性与选择偏差缺统一验收视图。 |
| Executor | 3.5 | 5 | 五协议 Rust 路径和原始接收打点已实现；真实 serving、Linux 容器与负载范围未验收。 |
| Scheduler | 4 | 4 | 六类 Plugin、到达计划、重复与 SLO 搜索已有；闭环目标压力资格已实现，跨部署实验顺序仍可完善。 |
| Metrics | 4 | 4 | 正式公式、窗口、unavailable、闭环压力资格和重复资格已实现；需改善跨 Run 不确定性解释。 |
| Saver | 3 | 5 | SQLite 单权威、事务与部分结果可靠；当前 C1000 短输出仍出现队列过载，须区分 Metrics 和 Saver 消费成本。 |
| Exporter | 3.5 | 4 | Console/HTML 均从 ResultReader 导出；跨部署决策视图可更完整。 |
| Observation | 4 | 4 | 独立进程读已提交事实，诊断降级可见；真实服务端 Trace 关联及开关性能范围待验收。 |
| TUI | 2.5 | 4 | Rich Live 和 HTTP 命令工作台均可用；操作流程仍偏命令列表，缺跨 Run 决策导航。 |

整体架构继续遵守[Stage Runtime 契约](plugin-runtime.md)：

```mermaid
flowchart LR
  L[Loader] --> N[Normalization] --> S[Selector] --> P[PreparedCorpus]
  P --> C[Scheduler] --> E[Executor] --> M[Metrics] --> V[Saver / SQLite]
  V --> X[Exporter]
  V --> O[Observation 只读]
  V --> R[ResultReader / HTTP API] --> T[TUI]
  O --> T
```

图是职责关系，不表示 Executor 直接绕过 SessionRunner，也不表示 Observation/TUI 参与正式计时。核心事实从 Engine 经 Metrics 和 Saver 可靠提交；Observation 只消费已提交结果。

## 1. Loader

**现状。** `hf-datasets` Plugin 支持 Hub、保存的数据集及本地 text/CSV/JSON/Parquet/Arrow；`LoaderHost` 校验 schema、追加稳定 `source_order`，逐批交接并管理 close。[当前实现](../perf_benchmark/plugins/loader/hf_datasets/__init__.py)、[契约](plugin-runtime.md#loader)。

**借鉴。** [GuideLLM 的数据源配置](https://github.com/vllm-project/guidellm/blob/0d1272adf0f0e1a14b1888d39bd3e0085b3fb590/docs/en/guides/datasets.md)把来源格式、split 和读取参数作为清晰的输入能力。可借其可发现的来源说明与可复用配方；不采用静默列名猜测，也不让 Loader 解释 Session/Turn。

**方案。** Trace 准备已在 manifest 记录输入文件 SHA-256；将相同来源身份原则扩展到一般本地数据源，并记录固定 Hub commit revision、split、Loader 配置和文件顺序。Run 条件比较须标明是否已核实。对本地 Parquet 大数据集，先用已有 `benchmarks/preparation.py` 比较 HF 读取、Normalization、总墙钟和 RSS；只有读取占比显著且目标格式明确时，新增直接使用现有 PyArrow Dataset Scanner 的专用 Loader Plugin。不要在公共 Host 引入无证据的预读队列。[已有预读调研](dataset-batch-prefetch-research.md)。

**验收。** 同一来源内容/顺序得到同一 `source_order` 和结果；内容变化使条件身份变化；取消/异常只关闭一次；缓存命中与未命中、40k/400k 级别数据分别报告准备墙钟和 RSS。源数据摘要不能泄露正文。

## 2. Normalization

**现状。** 已登记 15 个来源适配器；Plugin 只生成 `TurnDraft`，公共 Host 持有 token 计算、正文序列化、BlobStore 与规范 schema。[Plugin catalog](../perf_benchmark/plugins/__init__.py)、[契约](plugin-runtime.md#normalization)。官方 trace 的时间单位、hash 与因果关系已有确定性校验。

**借鉴。** [GuideLLM preprocess](https://github.com/vllm-project/guidellm/blob/0d1272adf0f0e1a14b1888d39bd3e0085b3fb590/docs/en/guides/datasets.md)显式记录列映射和长度策略。我们应借其“转换可审计”，保留目标长度、tokenizer 估计与真实 server usage 三种不同事实；不能把默认别名映射变成正式准备的自动 fallback。

**方案。** 未知数据集先增加 Run 外的 schema/样本检查命令：用现有 Arrow/datasets 枚举候选字段与类型，输出候选映射、时间单位歧义、样本引用。若人工处理确实成为瓶颈，再将 TypeSafe Choice 用于“会话 ID、消息正文、时间、长度字段”的离线建议，包含“无匹配”，保存概率和人工确认；最终发布显式配置或独立 Normalization Plugin。正式压测不调用模型，也不改变已有数据集的严格映射。[TypeSafe 构建指南](https://docs.typesafe.ai/concepts/how-to-build-with-system-one.md)、[候选值选择](https://docs.typesafe.ai/cookbooks/pre_parsed_value_extraction_cookbook.md)。

**验收。** 真实异构样本的字段映射准确率、漏报/误报和人工复核率可测；确认后的配置重复准备得到相同 plans、tokenizer 指纹与正文摘要；缺单位或候选不完整时明确拒绝。

## 3. Selector

**现状。** `all`、`created-turns`、`token-length`、`trace-timeline`、`trace-causal` 只返回最终顺序的 Arrow row indices；Host 保证完整 Session/图结构、ordinal 与顺序。正文不在选择表中。[Selector 契约](plugin-runtime.md#selector)、[Plugin catalog](../perf_benchmark/plugins/__init__.py)。

**借鉴。** [GuideLLM preprocess 的长度和前缀约束](https://github.com/vllm-project/guidellm/blob/0d1272adf0f0e1a14b1888d39bd3e0085b3fb590/docs/en/guides/datasets.md)说明选择策略必须附带输入分布和丢弃原因。其截断、拼接和 padding 会修改正文，若需要应由离线生成或 Normalization 负责，不移入 Selector。

**方案。** 先在离线 `dataset stats/compare` 和准备报告中展示 source→qualified→selected 的 Session/Turn 数，以及输入长度、输出目标、时间到达和前缀画像偏移。只有真实场景证明现有按来源顺序/阈值选择产生明显偏差时，再增加一个固定 seed、按完整 Session 分层抽样的 Selector Plugin；其输入仍是 metadata，输出仍是 indices，不增加通用采样框架。

**验收。** 顺序与完整性不变，抽样可重放；预先声明的画像分桶在选前/选后可比较；不足样本明确失败，不能悄悄补重复或切断多轮 Session。

## 4. Executor

**现状。** Chat、Completions、Responses、Embeddings、Rerank 五种 Plugin 共享 Rust HTTP Host。Python 准备并持有只读正文，Rust 拥有 HTTP/接收打点/SSE framing，协议 Plugin 解释 usage 和完成语义；Engine 收口 Attempt 生命周期。[Executor 契约](plugin-runtime.md#executor)、[Rust 验证](rust-executor-validation.md)。

**借鉴。** [vLLM `bench serve`](https://github.com/vllm-project/vllm/blob/027b6f3a22f40b057474f053278e6323d81462b9/vllm/benchmarks/serve.py)把客户端排队与请求计时分开；[vllm-bench](https://github.com/vllm-project/vllm-bench/blob/f3131823f167aa1e6f31a48be1ae15a18667a534/README.md)可作为同负载客户端开销的独立参照。不能将排队放进现有 TTFT/E2E，也不能凭语言选择宣称谁更快。[EvalScope trace](https://github.com/modelscope/evalscope/blob/06b4c67bc37d5482bdcca8b7a3dee335b9e6b5a7/docs/en/user_guides/stress_test/parameters.md)保存请求体/路由的方式需要脱敏和明确协议应用，不复制敏感 header。

**方案。** P0 不换执行架构：先在目标 vLLM/SGLang 上跑每协议可用性和实际 usage/非流式/取消测试；对同一负载分段报告 target→offered→admitted→request.start→first bytes→result.ready→settled，排队是诊断字段而非改写正式延迟。按短/长正文、短/长流、TLS/连接复用分矩阵交替对照客户端 CPU/RSS 与尾延迟。协议差异继续局限在各 Executor Plugin；若时间点/事实要新增，走受控 contracts→runtime→metrics→schema/reader 纵向改动。

**验收。** 本地 fixture 与真实服务分别报告；五协议实际响应与 usage/unavailable 契约一致；没有正文 lease 泄漏、取消后复用错误或服务端结果被客户端过载污染。目标 Linux 非 root 离线镜像须实际运行 smoke。[真实验收入口](experiments-and-control.md#显式真实-serving-验收)。

## 5. Scheduler

**现状。** 四种单/多轮开闭环及 timeline/causal 回放、constant/Poisson/Gamma/ramp、retry/cancel、重复与多指标 SLO 搜索已经存在。Plugin 只组合 `TrialPlan`/`TurnStrategy`，公共调度机制产生 offered/admitted/completed 和 drain 事实。[Scheduler 契约](plugin-runtime.md#scheduler)、[容量语义](sweep-slo.md)。

**借鉴。** [vLLM 的到达计划与 `client_queue_time`](https://github.com/vllm-project/vllm/blob/027b6f3a22f40b057474f053278e6323d81462b9/vllm/benchmarks/serve.py)提示把计划、实际 offer、准入和开始分开；[AIPerf sweep](https://github.com/ai-dynamo/aiperf/blob/62510dc2b2d86a2d7a07be1a4eacdefb03369f89/docs/tutorials/sweeps.md)把重复顺序与冷却明示。现有负载模型无需重做，也不将有限样本归一化后仍称为无条件 Poisson。

**方案。** 闭环目标压力资格已由 Metrics 基于时间加权 occupancy、Session 活跃事实、最小时长及样本分母判定。先补失败、取消、样本不足与客户端落后的验证和展示；应用层实验配方显式记录点的顺序、冷却/缓存声明和服务重启。只有正式事实缺项时才改契约。

**验收。** 目标上限高但服务/客户端未达到时判 indeterminate；真实 SLO 超标与客户端落后分开；重复/复测的 seed、来源顺序和终止原因可追溯；非单调搜索不强行给单一容量值。

## 6. Metrics

**现状。** Standard Backend 从冻结 MeasurementFact/TrialFact 计算五窗口、TTFT/E2E/TPOT/ITL、goodput、SLO、有效性、重复 bootstrap；公共 Runtime 管理 8192 队列、批处理和可靠发布。缺 usage、非文本和非流式保留 unavailable。[Metrics 契约](plugin-runtime.md#metrics)、[容量语义](sweep-slo.md)。

**借鉴。** [AIPerf 多 Run 收敛](https://github.com/ai-dynamo/aiperf/blob/62510dc2b2d86a2d7a07be1a4eacdefb03369f89/docs/tutorials/multi-run-confidence.md)明确独立实验单位、有效 Run 数、CI/CV 和停止规则；[MLPerf 规则](https://github.com/mlcommons/inference_policies/blob/master/inference_rules.adoc)强调先证实负载有效再发布性能结论。我们已有重复统计，不应再实现一个同名“置信区间”而混淆 Trial 中位数 CI、请求 P99 不确定性和 SLO 超标概率。

**方案。** 闭环压力资格与重复资格已有正式事实闭环；本轮在跨 Run compare 中公开每一指标的可比性、有效/缺失重复数和预设停止精度。若加入顺序停止规则，须在实验前冻结最大次数、最小次数、阈值和失败处理；探索性的 CV/KS 只作诊断，不能用大 p 值证明分布等价。指标计算继续只在 Metrics Backend，Exporter/TUI 只读取。

**验收。** 合成事实覆盖失败、取消、usage 缺失、不同窗口和相关多轮样本；分母、单位、availability、公式版本可逐项还原；重复失效不能被过滤后误判通过。

## 7. Saver

**现状。** SQLite 是每 Run 唯一权威结果；公共 SaverRuntime 深冻结记录，单 writer/事务/flush，8192 记录队列过载使 Run 失败并保存部分事实；ResultReader 提供类型化增量读取。[Saver 契约](plugin-runtime.md#saver)、[Observation 数据路径](observation.md#唯一数据路径与所有权)。

**借鉴。** [AISBench](https://github.com/AISBench/benchmark/blob/19018e9cc95dd517528221e01b03d1fd14336a14/README_en.md)用 JSONL 减轻在线落盘负担，但这只说明 writer 成本值得测量，不能证明改用 JSONL 更适合本工具；那会形成第二套 Run 事实并削弱事务和读取契约。

**方案。** 当前最先复测历史 C1000、4 输出事件、20 秒场景是否仍触顶。对固定负载测每秒生成的 ResultRecord 数/字节、Metrics→Saver 交接、事务时间、SQL/JSON 编码、checkpoint 与 WAL 增长，找出生产/消费差。只在证据指向的环节简化重复编码、索引或批内操作，保留队列 8192、单 writer 和过载失败。对照同一压力下 CPU、RSS、队列峰值和尾延迟；不得靠加队列、丢记录或延迟提交使测试“通过”。[历史证据](trace-improvement-validation-2026-09-21.md)。

**验收。** 失败/取消及 writer 故障后已提交 Attempt/Turn 可读，未提交的不伪造；持续短输出与长流各多轮通过既有准确性和性能门槛；写入优化不移动正式请求打点。

## 8. Exporter

**现状。** Console/HTML 只读 ResultReader，HTML 已显示 sweep 通过/失败边界、停止原因、请求画像与 Attempt 下钻；跨 Run compare 从正式 Metrics 派生。[Exporter 契约](plugin-runtime.md#exporter)、[HTML](../perf_benchmark/plugins/exporter/html/report.html)。

**借鉴。** [AIPerf sweep](https://github.com/ai-dynamo/aiperf/blob/62510dc2b2d86a2d7a07be1a4eacdefb03369f89/docs/tutorials/sweeps.md)对组合参数、失败轮次和 Pareto 候选做决策展示；[EvalScope 报告](https://github.com/modelscope/evalscope/blob/06b4c67bc37d5482bdcca8b7a3dee335b9e6b5a7/evalscope/perf/utils/report/generate_report.py)提供请求级查看。这些属于已保存事实的投影视图，不是新指标公式。

**方案。** 在现有比较报告上补实验矩阵：部署身份、负载轴、有效/预定/失效重复、质量关联、采样区间、冷却/缓存条件、容量边界和非单调警告。Pareto 只基于用户明确选择且相同条件可比的正式指标，列出每个候选的原始 Run/Trial 链接；条件未知时不排名。展示逻辑留在 Exporter/应用层，不新建结果数据库或 sweep 专用 ResultReader 接口。

**验收。** 同一 ResultReader 输入在 Console/HTML/Web/TUI 给出一致数值和 unavailable；混用公式版本/单位/部署条件时拒绝判胜；不平均多个 P99 冒充总体 P99。离线 HTML 不依赖远端脚本。

## 9. Observation（独立于八 Stage）

**现状。** Observer 子进程从 SQLite 已提交变更分页读取，Prometheus/OTLP/DCGM/Nsight 是可丢弃的诊断证据；请求测量、Saver 可靠路径与观察队列分离。Trace 有稳定身份、采样和可见丢弃数，真实网关/模型 Span 父子链仍未完成现场验收。[Observation 契约](observation.md)、[Trace 验证](trace-improvement-validation-2026-09-21.md)。

**借鉴。** [AIPerf 多端点 GPU telemetry](https://github.com/ai-dynamo/aiperf/blob/62510dc2b2d86a2d7a07be1a4eacdefb03369f89/docs/tutorials/gpu-telemetry.md)把设备/来源明示；资源指标只能解释上下文，不反推单请求 GPU 因果。我们保留现有 Alloy/Prometheus/OTLP 路径，重点补来源身份、采集覆盖、时钟同步和缺失原因。

**方案。** 先用真实 vLLM/SGLang + 网关做少量 `sample_rate=1` 功能请求，核对 traceparent、父 Span ID 与模型阶段证据；再恢复 1% 并进行 Observation on/off 同负载配对。Run 诊断面板显示采集窗口、覆盖率、时钟锚点误差、观察队列/OTLP 丢弃和服务版本。DCGM/Nsight 与 Attempt 只做时间窗关联。不要在请求热路径增加 SDK Span 或逐 chunk 日志。

**验收。** Observer 故障不改 Run 的成功/失败事实；关闭时不加载可选 SDK；on/off CPU、RSS、TTFT/E2E P99 与排队差异符合已冻结门槛，失败轮次完整保留。跨主机不同步时不声称网络分段耗时。

## 10. TUI（应用层，含两个入口）

**现状。** `run --tui` 是独立 Rich Live 进程，通过 Observer 的 Unix socket 读已提交快照；`perf-benchmark tui --url` 是 Rich 命令工作台，通过 HTTP API 列配置、启动/取消、看请求和比较。二者不读运行时可变对象，也不参与请求计时。[Live 实现](../perf_benchmark/app/live_tui.py)、[工作台实现](../perf_benchmark/app/tui.py)、[说明](observation.md#启用与查看)。

**借鉴。** [AIPerf 进度与多 Run 说明](https://github.com/ai-dynamo/aiperf/blob/62510dc2b2d86a2d7a07be1a4eacdefb03369f89/docs/tutorials/multi-run-confidence.md)提醒终端独占会限制 sweep/multi-run 交互。因此保留 headless CLI/批处理；TUI 是可中断的只读操作层，不用 TUI 内存当恢复状态。

**方案。** 先用已有 Rich 和 HTTP API 把命令列表组织成四个屏幕/视图：准备与服务能力、运行中目标/实际压力与事实新鲜度、结束后的有效性/SLO/质量证据、跨 Run 条件差异与下钻。运行中的 `q` 只关显示、取消必须显式操作；命令工作台保留无交互脚本入口。若 API 缺少某项，先在 ResultReader/应用投影补只读数据，不在 TUI 重算指标或轮询可变 Engine。只有现有 Rich 交互明显不足时再评估成熟 TUI 库，先不加新依赖。

**验收。** TUI 退出/重连/过期快照不阻塞 Run；1000+ 请求分页不整库载入；指标值、分母与 Web/HTML 一致；屏幕说明“近似预览”和 SQLite 正式终态，避免运行中直方图 P99 被当最终结论。

## TypeSafe 机会的横向判断

| 候选位置 | 适配度 | 模型只判断什么 | 代码继续负责什么 |
| --- | --- | --- | --- |
| Run 外未知数据集字段映射 | 高 | 从已发现候选中选字段、给出无匹配与不确定性 | 文件读取、schema/单位校验、映射确认、确定性 Normalization、来源摘要 |
| Run 后瓶颈线索排序 | 中 | 基于已提交事实判断哪类证据值得优先查看，或证据是否不足 | 正式指标、容量有效性、故障状态、事实链接和所有动作 |
| Executor 协议解析、Scheduler 准入或 Metrics/Saver 真值 | 低 | 不建立模型决策点 | 已有严格协议、计时、状态机、事务与公式 |

先用标注过的异构数据集验证字段映射能否减少人工时间和误映射；未达到明确收益时保留现有库和手工显式配置。瓶颈线索只在第一项证明有价值且积累了带根因的诊断样本后试点，输出是可撤销的建议而非正式结论。

## 跨能力实施次序

1. **G0 冻结证据与现有边界。** 当前没有可接入的 vLLM/SGLang 服务；先以本地 Go fixture 重跑 C1000 短输出和长流，按 Metrics/Saver 队列区分瓶颈。真实 Executor 五协议及 Linux 目标容器验收留待具备环境。
2. **G1 修复被证实的瓶颈并验证压力资格。** 在同条件多轮对照下解决实际 writer/交付瓶颈；Scheduler/Metrics 验证现有闭环目标压力资格，完整保留失败与缺失。准确性与客户端干扰门槛优先于吞吐数字。
3. **G2 固定 workload 和实验身份。** Loader 内容摘要、Normalization 显式映射/转换记录、Selector 选择偏差报告形成可重放数据包；应用层记录部署/缓存声明或核验证据。先从现有格式端到端打通，再扩场景。
4. **G3 改善决策界面。** Exporter、Web、TUI 共用 ResultReader/正式比较结果，展示跨部署矩阵、重复资格和 Pareto；Observation 增加真实服务端关联证据和覆盖率。展示不生成第二套结果真值。
5. **G4 条件性扩展。** 只有单机客户端经正式负载证明确实不足，才研究分布式发压的身份、时钟、故障与单 Run SQLite 归属；只有字段映射人工成本显著时才试点 TypeSafe；只有准备时间被读取主导时才试专用 PyArrow Loader 或一个在途批次。每项都先做最小端到端切片与对照验收。

## 本次研究的限制

上游链接固定至[上游复核](benchmark-upstream-refresh-2026-09-28.md)中的提交；本次未安装或运行这些外部项目，不给出跨工具性能排名。现状分基于当前源码、行为测试与已有验证记录；真实 GPU 服务、平台和短输出复测未在本次完成，因此 5 分无法授予任何能力。新增 Plugin 或事实字段实施前，须按[Plugin Runtime 契约](plugin-runtime.md)与相关 Stage 的设置解析、Mock 测试及纵向变更边界再核对。
