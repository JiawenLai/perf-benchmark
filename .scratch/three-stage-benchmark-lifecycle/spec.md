# Three-stage Benchmark Lifecycle

Status: ready-for-agent

## Problem Statement

当前 benchmark 把数据加载、规范化、筛选、请求构造、打流、结果计算和交付混在一条流程中。数据集在 Selection 前被物化成最终请求，导致只需要少量候选时仍然执行不必要的 tokenizer、媒体本地化和协议处理；运行期间还可能重新打开源文件或依赖 Selection 之外的隐含状态。

Trial、Sweep、并发、请求速率、历史回放和 SLO 搜索也存在重复配置。`[workload]`、`[traffic]`、`single`/`sweep` planner、独立 Orderer/Selector、重复的数量限制和多个 seed 来源会让数据需求、分配语义和执行顺序互相冲突。数据不足往往直到运行中才暴露，无法在准备阶段给出准确的 Demand/Pool 诊断。

结果层同时缺少统一的事实权威。在线观测可能被误用作 SLO 或报告依据，投影失败可能污染 Run 状态，远程交付失败可能反向覆盖本地结果，指标名称和统计口径也不一致。

## Solution

将生命周期固定为三个 application-level deep modules：

1. `Workload Preparation` 读取完整 Dataset Selection Scope，生成 Selection-independent Prepared Dataset，计算 Selection Demand，完成 Selection、Trial Allocation 和 selected-only Workload Construction，最终发布不可变 Execution Plan。
2. `Load Execution` 只消费 Execution Plan 和 Prepared Workload，按冻结的 Trial Allocation 执行 warmup/measured Attempts，并在所有终态和事实持久化后发布 Persisted Run Facts。
3. `Result Processing` 只消费 Persisted Run Facts，生成带 contract/formula identity 的 Result Projection；report、export 和 remote sync 都是独立的 Post-process Execution。

最高层验收 seam 是现有应用入口 `run_benchmark(EffectiveConfig)`，用临时 TOML、临时数据集、SQLite 结果库和 fake HTTP target 验证完整链路。Selection、Allocation、Projection 只补充必要的确定性边界测试。

## User Stories

1. 作为 benchmark 用户，我希望一次 Run 明确经过 Preparation、Execution 和 Result Processing，以便区分数据处理、请求打流和结果处理。
2. 作为应用维护者，我希望三个阶段是深模块而不是可配置 pipeline/DAG，以便每个领域模块继续拥有自己的能力。
3. 作为编排器维护者，我希望顶层协调器只连接三个阶段接口，以便不重复实现阶段内部策略。
4. 作为数据集用户，我希望 Parquet、CSV、JSON 等文件可以由 DuckDB 直接查询，并通过 PyArrow 批处理，以便不需要先经过额外 loader 读入 Python 对象列表。
5. 作为结果审计者，我希望 Prepared Dataset/Prepared Workload 使用 Parquet，而 Persisted Run Facts 继续使用 SQLite，以便分析数据和事实存储各自使用合适的物理格式。
6. 作为数据质量负责人，我希望声明的 Dataset Selection Scope 被完整加载、规范化和验证，以便未被 Selection 选中的坏记录不会被静默隐藏。
7. 作为准备维护者，我希望 Prepared Dataset 自包含全部 Canonical Workload Records、Candidates 和选择事实，以便运行时不再打开源文件。
8. 作为 independent workload 用户，我希望一条 Canonical Workload Record 对应一个完整 Candidate，以便选择和审计身份稳定。
9. 作为 conversation workload 用户，我希望完整 conversation 及其有序 turns 对应一个 Candidate，以便 Selection 永远不会选择部分对话。
10. 作为 Selection 用户，我希望只配置一个 typed Selection Policy，同时表达 eligibility、顺序和 per-user quota，以便不需要独立 Orderer/Selector 插件。
11. 作为 Selection 用户，我希望所有 Candidate 先按一个全局优先级排序，再执行 per-user quota 和总量截断，以便筛选顺序可预测。
12. 作为 Selection 用户，我希望所有 Candidate 都有 `created` 时按 created time；都没有时按源文件读取 list 顺序；混用时准备失败，以便默认顺序稳定。
13. 作为 token 选择用户，我希望 source usage 中已有 input/output token 时直接复用，缺失时才用 tokenizer 计算一次，以便不重复计算。
14. 作为复现用户，我希望只有一个顶层 global seed，且只有随机逻辑读取它，以便非随机排序不被 seed 改变。
15. 作为大数据集用户，我希望只对选中的 Candidates 执行最终 tokenization、媒体本地化和请求模板构造，以便 Selection 真正减少重型处理量。
16. 作为 Trial 用户，我希望 Prepared Workload 在 Allocation 前完成，但只保存 allocation-independent request/session templates，不保存最终 HTTP body。
17. 作为 Protocol 用户，我希望 auth、headers、serialization、session context 和最终 wire body 在运行时生成，以便 Prepared Workload 可被多个 Trial 只读共享。
18. 作为 Trial 配置用户，我希望所有调度配置都位于 `[trials]`，以便没有 `[workload]` 和 `[traffic]` 的重复权威。
19. 作为 Sweep 用户，我希望 `concurrencies = 8` 与 `concurrencies = [8]` 等价，列表顺序保持声明顺序，以便单点和多点配置简单一致。
20. 作为 closed-loop 用户，我希望只配置 concurrency，并在请求完成后补位，以便表达固定并发。
21. 作为 open-loop 用户，我希望配置有限 `request_rate`，并可用 concurrency 作为最大 in-flight 安全上限，以便区分到达节奏和并发保护。
22. 作为 historical 用户，我希望按历史时间产生到达，并可用 concurrency 作为最大 in-flight 安全上限，以便回放语义不依赖旧 traffic 表。
23. 作为 Trial 用户，我希望 `request_rate = inf` 不被用来伪造 closed-loop，因为无限 permit stream 与完成后补位不是同一语义。
24. 作为重复测试用户，我希望 `repetitions` 默认是 1，并同时表示计划 Trial 数和要求全部有效的 Trial 数，以便不再有 `min_valid_repetitions` 的第二数量权威。
25. 作为 Sweep 用户，我希望执行顺序固定为 Point-major、再按 repetition index，以便结果不受异步完成顺序影响。
26. 作为数据分配用户，我希望 Point Allocation 默认 reuse、Repetition Allocation 默认 disjoint，且两条轴独立，以便明确控制比较复用和重复独立性。
27. 作为数据不足用户，我希望 `on_exhaustion = fail` 在准备阶段预判并报告 Demand/Envelope 与当前 Pool 大小，以便不运行到一半才失败。
28. 作为循环采样用户，我希望 `on_exhaustion = cycle` 使用整个 Prepared Workload Pool 循环；只有 Pool 为空才失败，并给出一次非终止 shortfall diagnostic。
29. 作为循环采样用户，我希望每次 cycle 创建新的 Logical Request 或 Session occurrence，只复用 Prepared Workload 内容，不修改 prompt，也不添加 cycle 标记。
30. 作为分配审计者，我希望 Trial Allocation 在执行前一次性冻结，Trial 不会因为运行中耗尽而动态追加候选。
31. 作为 Candidate Demand 用户，我希望 measured count 只支持固定正整数或正的 concurrency multiplier（如 `x10`），不再按 Point 重复配置数量列表。
32. 作为 Adaptive SLO 用户，我希望 `[trials.slo]` 使用相同的 Trial、Allocation 和 Prepared Workload 语义，每个搜索点都是新的完整 Trial。
33. 作为 SLO 用户，我希望搜索默认使用 `interpolated`，也支持显式 `binary`，并使用 `concurrency_tolerance` 停止，而不是固定按 1 预估。
34. 作为 SLO 用户，我希望插值失败时退化为 midpoint，binary 始终使用 midpoint，以便搜索行为有确定 fallback。
35. 作为 SLO 用户，我希望先按配置顺序执行 seed prefix，形成 pass/fail bracket 后停止后续 seed，并完成 bracket 内搜索。
36. 作为 SLO 用户，我希望 stop criterion 在 bracket 形成前可以停止 seed 扩展，但不能打断已经形成的 bracket 搜索。
37. 作为 SLO 用户，我希望所有 seed 都没有 bracket 时正常结束并输出指导性诊断，而不是把合理但无 bracket 的配置提前判为非法。
38. 作为 SLO 用户，我希望 Demand Envelope 根据 Point/Repeat Allocation 和实际搜索方法、容差计算，并在 Pool 不足时按 `fail`/`cycle` 统一处理。
39. 作为质量配置用户，我希望 SLO 和 stop 都能配置多个 typed criteria，条件集合隐式使用 AND。
40. 作为质量配置用户，我希望同一 criteria set 中一个 canonical metric 只能出现一次，不能同时配置同一 metric 的 p90 和 mean；SLO 与 stop 两个 set 相互独立。
41. 作为指标用户，我希望未知 metric/statistic 或不支持的组合在准备前失败，并列出当前允许的组合。
42. 作为指标用户，我希望 metric、statistic、operator、kind 等 enum-like 字符串 trim 后大小写归一化；URL、路径、模型名、source field 和 header value 保留原始大小写。
43. 作为指标用户，我希望 `ttft`、`itl`、`e2el` 支持 `mean`、`median`、`min`、`max`、`p90`、`p95`、`p99`。
44. 作为指标用户，我希望 `decode_throughput` 支持 `am`、`hm`、`twm`、`tm`、`median`、`min`、`max`、`p90`、`p95`、`p99`。
45. 作为指标用户，我希望 `tpot` 支持 `am`、`twm`、`tm`、`median`、`min`、`max`、`p90`、`p95`、`p99`，但不支持 `hm`。
46. 作为指标用户，我希望 `tm` 固定为两端各去除 10% 的截断均值，样本不足时不删除样本。
47. 作为结果用户，我希望 `mean` 只用于只有一个均值口径的 latency metrics；`am` 用于存在多种均值口径的 `tpot`/`decode_throughput`，二者不是别名。
48. 作为结果审计者，我希望 Result Projection 的 metric/statistic 始终分字段保存，并保留单位、公式版本、availability 和 sample counts。
49. 作为运行维护者，我希望 Load Execution 使用 runtime credentials 构造 Protocol client，凭据不进入计划、Prepared Workload 或结果事实。
50. 作为 Feed 维护者，我希望 Workload Feed 只读取 Prepared Workload 和冻结 rank ranges，不重新 Selection、规范化、下载媒体或打开源文件。
51. 作为事实审计者，我希望只有所有 Logical Request/Attempt 终态、fact queue 排空、Trial/Run 终态持久化后 Load Execution 才成功。
52. 作为失败恢复用户，我希望中断 Run 保留审计事实但不原地续跑，重试创建新 Run identity。
53. 作为 Result Processing 用户，我希望相同 facts、projection contract 和 formula version 幂等生成同一 Result Projection，新 contract/version 共存而不覆盖历史。
54. 作为报告用户，我希望 report、export 和 remote sync 都是独立 Post-process Execution，交付失败不改写已完成 Run 或 Result Projection。
55. 作为安全负责人，我希望 Persisted Run Facts 默认不包含 prompt、response body、media bytes、credentials 或 authorization headers。
56. 作为数据保留管理员，我希望删除 Prepared Dataset/Prepared Workload 后仍可从 Persisted Run Facts 重投影、报告和导出。

## Implementation Decisions

- 生命周期固定为 `Workload Preparation -> Execution Plan -> Load Execution -> Persisted Run Facts -> Result Processing -> Result Projection -> Post-process Execution`。Adaptive Run 可以在完整 Trial Projection 后请求下一个 Trial，但不合并阶段所有权。
- 顶层阶段接口为 async 的 `WorkloadPreparer`、`LoadExecutor` 和 `ResultProcessor`。成功只发布不可变 reference；失败保留持久化 execution/status identity 和脱敏诊断，不返回部分成功对象。
- Dataset Loading 是固定 Module，使用 DuckDB 直接查询 Parquet/CSV/JSON 等文件，使用 PyArrow RecordBatch 进行 bounded 或 memory-mapped 批处理。它不是 Loader Plugin，也不暴露文件格式 loader 选择层。
- Prepared Dataset 和 Prepared Workload 使用 Parquet 作为分析/载荷 artifact；SQLite 继续作为 Persisted Run Facts 的事实库。
- Record Normalizer 是 Arrow batch-in/batch-out 的唯一 dataset semantics capability，产生 Canonical Workload Records 和 Normalization Rejections，不把 raw source representation 传播到下游。
- Prepared Dataset 是 Selection-independent 的完整 Candidate universe。它覆盖全部 Dataset Selection Scope，保存 canonical records、candidate membership、历史事实和选择所需字段；Selection 不会隐藏无效输入。
- Workload Construction 是同时负责 Candidate indexing 与 selected materialization 的配对 capability，不拆成独立 Indexer/Materializer Plugin seams。
- Selection 只有一个固定 typed Selection Policy。它可表达 input-token bounds、默认顺序和 per-user quota；内部可以使用 DuckDB SQL、streaming、top-K 或 external sort，但不改变逻辑结果。
- Selection 顺序先建立一个全局优先级，再执行 per-user quota，最后按 Selection Demand 截断。所有 Candidate 有 `created` 时按 created time；都没有时按多文件读取 list 顺序；created presence 混用直接失败。没有 stable_hash，也不向用户显示 Prepared Workload Rank。
- Selection Demand 由 Trial、warmup、measured count、concurrency multiplier、Point/Repetition Allocation 和 Adaptive Demand Envelope 推导，不在 Selection Policy 中重复配置 Trial 数量。
- source usage 已提供 input/output token 时优先复用；缺失时才使用 tokenizer 计算一次。Conversation Candidate 的 User Key 必须全有且保持一致，或全部缺失，禁止部分混用。
- Prepared Workload 在 Trial Allocation 前完成，保存 allocation-independent 的 request/session templates 和选中媒体引用，不保存最终 HTTP body。Protocol、headers、auth、serialization、Trial controls 和 Session context 在 Load Execution 生成最终请求。
- 所有 Trial 配置放在 `[trials]`。删除 `[workload]`、`[traffic]`、旧 `single`/`sweep` planner、`mode`、`search_method`、`threshold_tolerance_pct`、`min_valid_repetitions`、旧 `duration` 字段和重复的 flat allocation fields；`max_duration` 是 Trial 的最大执行上限，不是目标测量时长。
- `trials.kind` 只有 `closed-loop`、`open-loop`、`historical`。closed-loop 只按 concurrency 补位；open-loop 使用有限 request rate，并可有 max in-flight concurrency cap；historical 使用历史到达时间，并可有 max in-flight concurrency cap。`request_rate = inf` 不作为 closed-loop 别名。
- `concurrencies` 的正整数 scalar 与单元素 list 等价，声明的 list 顺序保持不变。`unlimited` 只用于 open-loop/historical，表示不增加安全 in-flight cap，但仍受已分配的有限 Candidate 数量约束，且不能用于 SLO 或 `xN` demand multiplier。
- `repetitions` 默认 1，同时表示计划 Trial 数和该 Point 合格所需的全部有效 Trial 数。执行顺序固定为 Point-major，再按 repetition index。Adaptive Sweep Point 继承完整 repetitions。
- Point Allocation 默认 `reuse`，Repetition Allocation 默认 `disjoint`，两轴独立。四种组合分别决定 Point 是否共享 Allocation Block、Repetition 是否共享 Block；两者 disjoint 时每个 Trial 独立。
- Trial Allocation 在执行前冻结。一个连续 Pool cursor 先分配 warmup，再分配 measured；`cycle` 可以跨 Pool Pass，但不会在运行中追加 Allocation。每次 cycle 创建新的 Logical Request/Session occurrence，只复用 Prepared Workload 内容，不修改 prompt。
- `on_exhaustion = fail` 在准备阶段验证静态 Demand/Envelope 是否超过完整 Prepared Workload Pool，并报告期望数量、实际数量和 shortfall。`cycle` 使用全部 surviving Candidates 形成有限 Pool 并循环；只有零 Candidate 才终止失败，同时记录一次 Demand/Pool diagnostic。
- measured candidate count 只接受固定正整数或正 concurrency multiplier（如 `x10`）。不支持每个 Point 单独的 count list、隐式 interpolation 或 `all` 作为公共 Trial demand。
- `[trials.slo]` 的存在把 declared numeric concurrencies 作为按顺序执行的 seed prefix。`method` 默认 `interpolated`，也支持 `binary`；不保留 `search_method`。
- Binary 在 bracket 内使用 midpoint；interpolated 使用已观测 Result Projection 估计下一点，估计不可用时回退 midpoint。两者都结合 `concurrency_tolerance`，当 bracket 宽度不大于 tolerance 时停止。Demand Envelope 不固定假设 tolerance=1。
- SLO 先执行 seed，形成 pass/fail bracket 后停止后续 seed；stop criterion 只能在 bracket 形成前停止 seed 扩展。无 bracket 时执行完 seed 并打印调整并发范围的指导性诊断。Hard failure（client health、max duration、Pool fail 等）始终优先。
- SLO 和 stop 都使用 typed `MetricCriterion` list，集合隐式 AND，每个 set 内 canonical metric 只能出现一次。Metric/statistic/operator 先 trim、case-fold，再校验；未知项和不支持组合在准备前列出允许值并失败。
- Metric Catalog 的 canonical metric 为 `ttft`、`tpot`、`itl`、`e2el`、`decode_throughput`。`ttft`/`itl`/`e2el` 支持 `mean`、`median`、`min`、`max`、`p90`、`p95`、`p99`；`decode_throughput` 支持 `am`、`hm`、`twm`、`tm`、`median`、`min`、`max`、`p90`、`p95`、`p99`；`tpot` 支持 `am`、`twm`、`tm`、`median`、`min`、`max`、`p90`、`p95`、`p99`，不支持 `hm`。`mean` 与 `am` 不是 alias。
- `am`、`hm`、`twm`、`tm` 分别表示 arithmetic mean、harmonic mean、token-weighted mean、two-sided 10% truncated mean；`tm` 的两端截断比例固定为 10%。时间阈值使用带单位的字符串，吞吐/计数阈值使用 typed numeric；单位不匹配在准备前失败。
- Prepared Dataset、Selection、Prepared Workload、Persisted Run Facts 和 Result Projection 各自拥有完整 identity、provenance、availability 和 formula/contract version。无法验证依赖等价时重建或失败，不猜测 cache hit。
- Load Execution 在首个 Attempt 前创建 Run identity、持久化 Trial plan/allocation，并用 runtime credentials 构造 Protocol client。Workload Feed 只打开 Prepared Workload。
- Load Execution 成功前必须停止 admission、完成 Logical Request/Attempt 终态、关闭 Feed/streams、排空 fact queue、持久化 Trial/Run 终态。持久化失败使 Execution 失败；中断 Run 保留事实但不可原地续跑。
- Online Observation 只用于进度、健康和诊断。Adaptive planning、SLO、正式质量和报告只接受完整 Persisted Run Facts 上的 canonical Result Projection。
- Result Processing 只消费 Persisted Run Facts，不重新打开 Prepared Dataset、Prepared Workload 或敏感 payload。相同 facts/contract/formula 幂等；新版本创建共存 projection。
- report、export、remote sync 各自创建 Post-process Execution，并绑定精确 Result Projection。交付失败或重试不改变 completed Run 或 Result Projection。
- 不保留向后兼容层、migration 或 fallback。旧字段、旧 metric 拼接名、旧 Orderer/Selector seam、旧 workload/traffic authority 在新实现中直接删除。

## Testing Decisions

- 主验收 seam 是 `run_benchmark(EffectiveConfig)` 的完整应用流程，使用临时 TOML、临时 dataset、SQLite result store 和 fake HTTP target。测试验证外部行为、artifact identity、持久化状态、错误诊断和 payload 安全，不绑定私有 helper、SQL 布局或物理查询计划。
- Workload Preparation 测试验证 DuckDB/PyArrow 文件读取、Arrow batch normalization、全量 canonical validation、Prepared Dataset 完整性、created/source-list 顺序、usage/tokenizer 一次性规则、Selection Policy、per-user quota 和 selected-only materialization。
- Selection 测试验证全局排序优先于 quota、created presence 混用失败、conversation Candidate 不被拆分、输入 token bounds、用户 key 约束、固定 Demand 和 Pool shortfall diagnostics。
- Allocation 测试验证 scalar/list concurrency 等价、Point/Repeat reuse/disjoint 四种组合、Point-major 顺序、warmup-before-measured、`cycle` 的新 occurrence、`fail` 的准备阶段预判和 SLO Demand Envelope。
- Scheduling 测试验证 closed-loop 只看 concurrency、open-loop request rate 与安全 cap、historical arrival 与 cap、`request_rate=inf` 拒绝作为 closed-loop 别名、unlimited 约束和 max duration。
- SLO/stop 测试验证 typed AND criteria、同一 metric 重复拒绝、大小写归一化、Metric Catalog 组合校验、am/hm/twm/tm 统计选择、bracket precedence、interpolated/binary、tolerance-aware refinement、no-bracket diagnostic 和 stop precedence。
- Load Execution 测试验证 Feed 只读取 Prepared Workload、runtime credential 隔离、Protocol wire assembly、warmup/measured lifecycle、bounded queues/backpressure、fact ingestion failure、cancellation、drain 和 cleanup。
- Result Processing 测试验证完整 facts 才能产生正式 projection、online observation 不可替代 projection、projection 幂等、formula/contract 共存、partial projection 不发布和 post-process failure isolation。
- 资源测试验证 dataset batches、DuckDB/PyArrow scan、Selection 临时状态、materialization、Feed prefetch、fact queues 和 projection queries 都有固定或配置上界，内存不随原始数据集和 Attempt 总数无界增长。
- 测试优先复用现有 dataset preparation、prepared candidate selection、selection allocation、feed、trial phase、adaptive sweep、fact ingestion、projection、cache lifecycle 和 application integration tests；只有缺少完整行为覆盖时才增加新 seam。

## Out of Scope

- 通用可配置 pipeline/DAG engine 或新的 `[pipeline]`、`[traffic]`、`[workload]` 包装配置。
- 独立 Orderer、Selector、Candidate Indexer、Workload Materializer Plugin seams。
- 在 Selection/Normalization 前截断 Dataset Selection Scope，或允许 Selection 隐藏 canonical validation failure。
- 对 conversation turns 单独排序、截断或计数。
- 将 Protocol HTTP body、runtime credentials、response body、authorization headers 或 media bytes 存进 Prepared Workload、Execution Plan 或 Persisted Run Facts。
- 在运行中追加 Trial Allocation，或把 cycle-n 写入 prompt。
- 用 `request_rate = inf` 伪造 closed-loop，或在 `unlimited` 下使用 SLO/`xN` multiplier。
- 将 Online Observation 作为 SLO、capacity、stop 或最终 report 的权威输入。
- `tpot.wm`、`tpot.hm`、`decode_throughput` 的未知 statistic alias、`mean`/`am` 兼容别名和旧拼接 metric 名。
- 本 spec 内选择新的 dataset profile、Protocol provider、报告布局、远程 sink 或未注册的 metric formula。
- 本 spec 内拆分 implementation tickets；后续工作应按可验收 tracer-bullet 依赖边拆分。
- 未经明确请求创建 commit、push 或 pull request。

## Further Notes

- 本 spec 使用 `CONTEXT.md` 中的 Workload Candidate、Selection Policy、Selection Demand、Prepared Dataset、Prepared Workload、Trial Allocation、Persisted Run Facts、Result Projection 和 Post-process Execution 术语。
- 现有实现仍包含旧配置和旧 metric 命名；本 spec 描述目标契约，不为旧行为添加兼容层。实现时应先建立最小端到端链路，再按依赖边迁移并删除旧路径。
- 现有 ADR-0051 至 ADR-0062 记录了三阶段生命周期、Selection、Dataset Loading、Allocation、Adaptive SLO 和 Sweep termination 的已确认取舍；实现必须保留这些边界。
- 规格状态为 `ready-for-agent`，但不表示当前代码已经满足全部契约；最终完成需要通过主 seam 的端到端验收和 focused boundary tests。
