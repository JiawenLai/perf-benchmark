# AgentX 能力补齐：影响评估与合入建议

日期：2026-10-26。评估基线：本项目 `e36eab999ecb0c298af348091e0a20719f165bed`；官方 `agentx-v1.0.7` 对应 `0f885254c30522e58b601848ca70d5bed1662694`，已核查官方后续 master `e4bb2f835ffedbbe6b76252ea5c93caec68c5faf` 的相关修复。

本文保留修改前的决策材料；其中“当前”指上述评估基线。后续选择性实现及验证状态见
[2026-10-27 能力补齐与验证](agentx-implementation-validation-2026-10-27.md)，不要将本文历史状态当作当前实现结论。

## 结论

**值得选择性合入，不值得直接移植整套官方工具，也不宜一次性把所有差距塞进现有回放路径。**

1. **优先修复数据与回放准确性。** 来源记录、扁平并发链恢复、正确前驱、子任务首请求偏移和确定性 hash 正文生成，直接服务于本项目“结果准确”的一级目标。这些不是为了跟随官方参数，而是现有能力的准确性和可追溯性问题。
2. **整树并发、循环补位和每次重放的缓存隔离值得建设。** 它们能表达 agent 业务压力，应作为明确命名的 Scheduler 能力，复用现有执行、资源和持久化基础设施。不能重新解释已有请求并发或分支 Session 并发参数。
3. **完整官方模式必须包含 t* 快照预热及正确交接，但不宜与第一批修复捆绑合入。** 这是生命周期与测量边界的变更，必须形成独立、可验收的闭环；在它完成前，不宣称官方方法等价。
4. **保留本项目现有通用指标。** 按需增加有独立名称的 AgentX 派生结果和场景有效性，不能改写 ITL、TPOT、吞吐或通用 TrialValidity 的原有含义。

上述成本判断来自代码与契约分析，并非开发工时或性能实测。没有证据支持“合入后更快”或“性能开销可以忽略”的结论。

## 首先区分两个验收目标

用户已明确要求“官方全部公开性能 trace 数据集、全部有效记录和回放语义”。不能将它缩减成能读取 JSONL 或跑通少量样本。

| 目标 | 必须证明什么 | 不能用什么替代 |
|---|---|---|
| 全量保真回放 | 固定数据集发布版本；核对每条有效源请求、context chain、SPAWN/JOIN 和时间关系；每条请求按有限源验收计划执行；保持来源身份可追踪 | 文件能读、少量样本通过、随机运行足够久 |
| 官方稳态方法复现 | 树级并发、循环补位、t* 初始状态、缓存隔离、预热交接、正式窗口和对应版本的场景规则一致 | 普通固定请求数 warmup、有限源 causal 回放、通用 SLO 通过 |

官方稳态模式可能从轨迹中途开始，并重复执行部分轨迹；某些历史请求只成为预热上下文。它通过验收，也不能证明源数据的每条请求都执行过。两个目标都可以保留，但必须分开给结论。

## 对项目的具体影响

| 能力 | 收益与不做的后果 | 主要影响范围 | 合入判断 |
|---|---|---|---|
| 来源与全量审计 | 防止把其他发布版本错误标为固定的 256k 来源；建立源记录到 prepared plans 的守恒证据 | 离线 corpus、manifest、数据集验收 | 优先；不能依赖一次抽样证明全量 |
| context-chain 与因果时序 | 防止无关并发链被串行化，防止子任务首请求提前；直接影响真实到达压力和缓存访问顺序 | AgentX 离线图构造，必要的 causal 等待语义与行为测试 | 优先修复现有失真；尽量复用 `CausalNode/Dependency` |
| 确定性 hash 正文 | 相同输入、tokenizer、seed 和生成版本可复现，跨 worker 准备不因执行顺序变化 | 离线 Rust inflator、Python 准备入口、生成 provenance | 优先；必须固定随机映射和根作用域 |
| 扩大 tokenizer 支持 | 支持目标模型并准确控制输入长度、共享前缀和特殊 token | 离线生成与长度校验 | 值得；不能仅删除 Qwen 断言，也不承诺未经验证的任意 tokenizer |
| 整树 lanes、循环补位 | 控制同时活跃的 agent tree，维持稳态；有限源模式本身不提供这个含义 | Scheduler、重放实例化、类型化负载事实和读取展示 | 值得单独完整交付；不能直接给 causal 打开通用 cycle |
| 每次重放缓存隔离 | 防止反复使用同一轨迹产生不真实的跨轮命中 | 重放身份、Executor 正文构造和缓存观测 | 与循环一起交付；传了 salt 不等于后端已生效 |
| t* 快照与预热交接 | 从轨迹中段的上下文和缓存工作集开始，接近官方稳态初始化 | 准备计划、公共 Host、阶段边界、正式测量窗口、资源生命周期 | 完整官方模式必需；当前影响最大，先定契约再实现 |
| AgentX 派生指标与有效性 | 支持可信的跨工具比较和官方场景检查 | Metrics、正式结果与 ResultReader；必要时新增最小可靠事实 | 按场景增加；不覆盖通用定义，不另建结果库 |

### 现有实现应继续复用

现有整图原子预留、SPAWN sticky 处理、请求时间戳、Attempt/Turn 事实、失败与取消保留、SQLite 可靠交接、ResultReader，以及预热后的 prefix-cache 窗口观测均有价值。它们不因为官方采用另一套框架而需要推倒重来。

项目已经有 `datasets`、`pyarrow`、`orjson`、`tokenizers`、`transformers` 和内部聚合所需的 `duckdb`。这些库可继续承担加载、结构化数据和 tokenizer 能力；没有理由仅为 AgentX 再引入整个 AIPerf 多进程框架。参考官方模块时，复用的是经验证的语义与设计，若实际复制代码则核查许可证和依赖。

## 三处不能低估的改动

### 1. 树级并发不是修改一个参数名称

当前 causal 模式为整图原子预留容量，但 `max_active_sessions` 按分支 Session 计数，HTTP 请求另受并发限制。官方 lane 则对应根与其全部后代，整树完成后才补下一棵树。这些都是合理模型，含义不同。

现有 `SessionStream` 的循环创建新的 Session/Turn 身份，但复制原有 causal node 和依赖身份；运行图又按 `graph_id` 索引。因此不能直接开放通用 cycle 来声称支持树级重放。

最小完整设计必须同时解决：每轮图与节点的执行身份、稳定的源身份关联、整树完成判定、补位、取消和 drain，以及独立的树并发事实。若提供树吞吐，则必须保存其窗口与分母。继续保持 `Run → Trial → Session → Turn`，不把“tree”添加成新的领域层级。

依据：[当前图调度与容量](https://github.com/Loading-Universe/perf-benchmark/blob/e36eab999ecb0c298af348091e0a20719f165bed/perf_benchmark/plugins/scheduler/trace_causal/__init__.py#L151-L220)、[当前重放实例化](https://github.com/Loading-Universe/perf-benchmark/blob/e36eab999ecb0c298af348091e0a20719f165bed/perf_benchmark/pipeline/preparation/streaming.py#L491-L518)、[官方整树回收](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/timing/strategies/agentic_replay.py#L364-L441)。

### 2. t* 预热不是增加 warmup 请求数

当前准备流程发生在正式 Metrics、runtime 和 Engine 创建之前，返回的是准备汇总事实。预热从所选 plans 开头取固定请求数，随后清理并关闭 runtime，正式阶段重新创建执行资源；warmup 与 formal 的 cache salt 也不同。

官方方法选取轨迹时刻 t*，恢复当时活跃的流、上下文与关联状态，再衔接正式负载。要支持它，必须明确所选源位置、各 chain 偏移、SPAWN/JOIN 状态、sticky 和缓存作用域如何交接，以及预热请求与跨边界请求如何计入正式窗口。

当前 AgentX 使用完整 prompt snapshot，不能仅因 Engine 存在私有 history，就预先断定必须增加“live history 恢复”接口。若没有跨阶段在途请求，窄的不可变初始状态可能足够；若要求同一运行期连续 warmup→measurement，则必须提供明确的阶段与测量边界。当前证据尚不足以选定其中一种实现，不能将未验证设计包装成已完成方案。

这不应通过 Scheduler 直接访问 Metrics、隐藏重置计数或再建一套请求结果实现，也不能把 ramp 阶段改名为 t* warmup。

依据：[当前 Trial 创建顺序](https://github.com/Loading-Universe/perf-benchmark/blob/e36eab999ecb0c298af348091e0a20719f165bed/perf_benchmark/pipeline/execution/trials.py#L162-L198)、[当前预热生命周期](https://github.com/Loading-Universe/perf-benchmark/blob/e36eab999ecb0c298af348091e0a20719f165bed/perf_benchmark/app/preparation.py#L63-L144)、[官方阶段设计](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/timing/strategies/agentic_replay.py#L3-L50)、[snapshot primers](https://github.com/SemiAnalysisAI/agentx-harness/blob/0f885254c30522e58b601848ca70d5bed1662694/src/aiperf/timing/strategies/agentic_replay.py#L625-L716)。

### 3. 同名指标不代表相同测量口径

本项目 ITL 表示相邻输出事件的时间间隔；TPOT 使用首末输出时间及 token 数。官方请求级 ITL 使用 `(RequestLatency − TTFT) / (OSL − 1)`；后续沿调用链核实该普通 RequestLatency 的端点为最后内容输出，不是 HTTP 收尾。不能直接将本地 ITL 改名或改公式后沿用原来的比较结论。

本项目 `workload_completion` 可作为总输出吞吐的对照起点，但其含义是窗口内成功完成 Turn 的完整 token 总和除以窗口时长，并非严格落在窗口内的生成 token。只有请求集合、时间边界、失败资格和缺失 usage 处理一致，才可能判断两者等价。

若增加官方派生值，由 Metrics 计算并可靠保存，Exporter 通过 ResultReader 展示；已有计时、usage 和窗口事实原则上可支持相关派生，不需要新增逐 chunk 观测。通用 validity、SLO 和 AgentX 场景可提交性分别表达；场景不合格不改写请求成功事实。后续核查确认官方普通成功样本聚合与含失败的 adjusted 聚合分开；不能仅据类型 flag 改写普通百分位样本集。

如果 context overflow 等场景条件无法从现有可靠事实准确判定，应新增最小的类型化事实及来源，或保留 unknown；不靠错误文本的智能猜测生成正式结论。

依据：[本项目公式](https://github.com/Loading-Universe/perf-benchmark/blob/e36eab999ecb0c298af348091e0a20719f165bed/perf_benchmark/plugins/metrics/standard/formulas.py)、[本项目有效性](https://github.com/Loading-Universe/perf-benchmark/blob/e36eab999ecb0c298af348091e0a20719f165bed/perf_benchmark/plugins/metrics/standard/validity.py#L9-L104)、[官方指标与可提交性说明](https://github.com/SemiAnalysisAI/agentx-harness/blob/e4bb2f835ffedbbe6b76252ea5c93caec68c5faf/docs/benchmark-modes/semianalysis-agentx-faq.md#7-reading-the-results-metrics-validity-and-submission-requirements)。

## 建议的交付与合入边界

每批都交付自身完整的端到端能力，不用兼容层、临时 fallback 或待替换框架衔接。

| 批次 | 完整交付范围 | 合入前证据 | 完成后可以声称什么 |
|---|---|---|---|
| A：准确有限源回放 | 修正来源、并发链和时间关系；确定性生成；明确支持的 tokenizer；全部官方目标数据集清单与审计 | 固定 revision 与文件校验；源请求/准备请求守恒；无静默过滤；并发链、SPAWN/JOIN、子流偏移反例；同 seed、不同 worker 准备一致；完整请求 token 和共享前缀验证 | 对已完成全量审计及执行验收的发布版本，声明全量保真支持；不能提前覆盖未验证版本 |
| B：树级稳态回放 | lanes、整树循环、独立执行身份、缓存隔离、停止与 drain，并有正式负载事实 | 源耗尽后仍能持续运行；根先结束而子任务未结束时不补位；循环无身份冲突；取消保留事实；缓存机制实证；有界正文工作集；同条件开销与尾延迟对照 | 支持树级稳态负载；尚不能声明完整官方初始化与成绩等价 |
| C：完整官方场景 | 固定官方版本的 t*、预热交接、正式窗口、派生指标和场景校验 | 同一小轨迹与官方逐事件对照；跨窗口请求归属；失败、缺失 usage 与溢出分类；真实模型/缓存验证；完整场景验收报告 | 仅对证据覆盖的版本和配置声明方法对齐；是否可提交仍以完整规则结果为准 |

第一批还需保留两个区别：本项目同 seed 可复现，不自动等于与官方生成相同字节；支持某个 tokenizer，不自动等于任意 tokenizer 都有精确长度与拼接保证。前者还依赖语料、派生算法、根作用域、尾块规则和角色拼装。

B、C 的顺序不是临时架构：A 保留有独立价值的有限源回放；B 提供独立负载模型；C 组合为官方场景。若 C 所需的窗口契约未确定，不应为它提前扩建公共生命周期框架。

## 不建议合入的做法

- 为形式一致而整体引入官方框架、另写 HTTP 执行系统或并行结果存储。
- 把官方默认时长、idle cap、失败阈值等变成所有压测的默认规则。
- 用新含义覆盖现有并发字段、ITL、TPOT、goodput 或 validity；对废弃接口则直接删除，不加兼容解释层。
- 把服务端 salt 与官方首轮前缀标记当成未经验证的等价机制。
- 用随机稳态测试的执行总数证明全量源记录覆盖，或者用样本成功证明全部数据集支持。
- 用 AI 智能判断替代正式请求解析、依赖关系、token 数、错误分类或提交资格。按 TypeSafe 的适用边界，智能判断可辅助离线发现陌生格式、解释诊断和提出映射候选；正式执行仍需确定规则、验证器和可追溯事实。本次没有值得进入正式热路径的 TypeSafe 替换点。

## 当前证据与未完成工作

已完成代码、契约和固定官方版本的对照；既有 sticky、prefix-cache 相关的四个测试文件共 34 项通过。本轮影响评估没有改产品代码，未重复运行测试。这些结果不能替代新增能力的验证。

尚未完成全部官方发布数据的下载与逐条审计、全量执行、跨 tokenizer 精确长度验证、准备阶段时间/磁盘/内存实测、真实模型 AgentX 对照，以及新增调度/交接能力的性能验收。此前全套 pytest 未取得完成结果，不能报告为全套通过。

当前可以确定的是合入方向和风险边界，不能确定完整官方模式的实现成本或性能收益。建议先落实 A；B 与 C 按上述独立闭环推进。任何批次的合入判断，都以该批验收证据为准，不以“与官方看起来类似”代替。
