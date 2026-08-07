# Three-stage Benchmark Lifecycle

Status: ready-for-agent

## Problem Statement

当前 benchmark 的数据准备、请求打流和结果处理由同一应用流程编排，但边界不够清晰。数据集在 Selection 之前已被全量构造成最终 workload，导致即使用户只选择排序后的前 1000 个候选项，后续 tokenization、媒体本地化、协议能力校验和请求级物化仍可能覆盖全部数据。这使 Selection 无法真正减少重型处理量，也混淆了 Prepared Dataset、Selection 和可请求 workload 之间的语义。

当前对外还曾将 Orderer 和 Selector 表达为独立缝隙，而排序、过滤、quota、确定性随机和数量需求共同决定最终 Selection。独立插件会重复数量权威，增加中间产物，并阻碍实现使用 streaming、top-K、external sort 或融合查询优化执行。

请求执行与结果派生也没有形成足够深的应用级契约。在线观测、持久化事实、指标投影、报告、导出和远程同步的成功语义容易相互污染，从而影响失败恢复、自适应 Trial 的决策权威、公式版本共存和敏感载荷的生命周期。

## Solution

将完整 benchmark 生命周期组织为三个应用级深模块：Workload Preparation 将声明意图和完整数据源转换为不可变 Execution Plan；Load Execution 仅消费该计划，执行 benchmark Attempts，并在终态和事实持久化后产生 Persisted Run Facts；Result Processing 仅消费自包含、无 payload 的持久化事实，产生不可变、版本化的 Result Projection，再独立执行报告、导出和远程同步。

Workload Preparation 仍会对声明的 Dataset Selection Scope 进行全量加载、规范化、验证和 Workload Candidate 索引，因此未被选中的无效记录仍会使准备失败。Prepared Dataset 自包含全部 Canonical Workload Records、Candidate 成员关系和可重复 Selection 所需事实，后续不再打开原始数据源。

在该全量且轻量的候选宇宙上，单一 Selection 模块应用 Selection Policy 与由 Trials、warmup、measured count、concurrency multiplier 和 reuse/disjoint 分配规则推导的 Selection Demand。Policy 同时表达 predicates、order、quotas、seeds 和可选的显式 candidate-pool cap，不再暴露独立 Orderer 和 Selector 缝隙，也不用普通 selector limit 重复 Trial 数量需求。Selection 与 Trial Allocation 冻结并通过数据充足性校验后，配对的 Workload Construction 才只对选中 candidates 执行最终 tokenization、媒体本地化、Protocol 能力校验和 request/session/turn 物化，得到可由多个 Trials 共享的 Prepared Workload。仅当 Selection Policy 依赖精确 token 事实时，才为全部 candidates 构建可复用 Candidate Token Index。

三个阶段都使用 async 应用接口，自行隐藏有界阻塞 worker、背压、取消、清理、持久化与脱敏错误转换。每个阶段成功时只返回一个不可变引用，失败时返回带持久化执行身份的类型化错误，不返回混合部分成功对象。

## User Stories

1. 作为 benchmark 用户，我希望一次 Run 明确经过 Workload Preparation、Load Execution 和 Result Processing，以便我能区分数据处理、请求打流和结果处理。
2. 作为应用维护者，我希望三个阶段是深模块而不是新的 TOML 包装层，以便底层 capability 仍由现有领域模块拥有。
3. 作为编排器维护者，我希望 Run coordinator 只连接三个阶段接口，以便它不重新实现阶段内部策略。
4. 作为配置使用者，我希望保留按 target、dataset、selection、workload、trials、quality 和 results 表达的领域意图，以便不需要学习通用 pipeline 配置。
5. 作为可复现性审计者，我希望准备绑定、route、contract 和 dependency 在任何重型工作之前冻结，以便运行期不会悄然更换语义。
6. 作为数据集用户，我希望声明的 Dataset Selection Scope 被完整加载和规范化，以便结果不是未声明的 source sampling。
7. 作为数据质量负责人，我希望未被选中的无效记录仍使 Workload Preparation 失败，以便 Selection 不会隐藏源数据错误。
8. 作为数据准备维护者，我希望 Prepared Dataset 完整保存 Canonical Workload Records，以便后续处理不再打开原始数据源。
9. 作为 Selection 维护者，我希望 Prepared Dataset 包含 Workload Candidates、成员关系和选择事实，以便 Selection 不需要物化完整请求。
10. 作为 independent workload 用户，我希望每个独立 Canonical Workload Record 形成一个稳定 candidate，以便 Selection 与源记录身份可追溯。
11. 作为 Session workload 用户，我希望完整 conversation 及其有序 turns 形成一个 candidate，以便 Selection 永远不会选出部分对话。
12. 作为 workload adapter 作者，我希望 Workload Construction 同时拥有 candidate indexing 与 selected materialization 语义，以便两个操作不会由不兼容的可配置实现完成。
13. 作为插件契约维护者，我希望 candidate Indexer 和 workload Materializer 不成为两个独立 Plugin 缝隙，以便 candidate membership 与最终 workload 保持一致。
14. 作为 Selection 配置使用者，我希望使用一个 Selection Policy 同时表达过滤、排序、quota、seed 和显式 candidate-pool cap，以便我不用拼装 Orderer 和 Selector。
15. 作为 Selection 模块维护者，我希望仅暴露一个稳定 Selection 缝隙，以便内部可使用 streaming、top-K、external sort、SQL window 或融合查询。
16. 作为 Trial 配置使用者，我希望 Selection Demand 由 warmup、measured quantity、concurrency multiplier 和 reuse/disjoint 规则统一推导，以便不存在相互冲突的数量权威。
17. 作为 Selection 配置使用者，我希望普通 Trial 数量不会被重复配置成 selector limit，以便数据充足性判定唯一。
18. 作为高级 Selection 用户，我希望仍能显式限定 candidate pool，以便该限制被记录为 Policy 语义而不是被误解为 Trial demand。
19. 作为可复现性审计者，我希望 Selection 保存有序 candidate identities、policy、demand、algorithm identity 和 hash，以便选择可验证和重放。
20. 作为大数据集用户，我希望选择排序后的前 1000 个 candidates 时，只有这 1000 个 candidates 被最终物化，以便减少后续处理时间和资源。
21. 作为运行规划维护者，我希望 Trial Allocation 在 workload materialization 之前冻结，以便数据短缺在 tokenization、媒体下载或请求构造前失败。
22. 作为 warmup 用户，我希望 warmup 与 measured demand 被一起纳入 Selection 和 Allocation，以便预热不会在执行时意外消耗 measured units。
23. 作为 Sweep 用户，我希望 reuse 和 disjoint 规则在 Selection Demand 和 Allocation 中保持一致，以便多 Trial 共享或隔离数据的行为可预期。
24. 作为 Adaptive Sweep 用户，我希望 Workload Preparation 按冻结的自适应包络预留有界需求，以便后续动态 Trials 不超出已验证数据预算。
25. 作为 tokenizer 资源维护者，我希望仅当 Selection Policy 依赖精确 token 事实时构建全量 Candidate Token Index，以便普通 Selection 不会为全部 candidates tokenization。
26. 作为 token-based Selection 用户，我希望 Candidate Token Index 由 Prepared Dataset、tokenizer fingerprint 和 token-count contract 唯一识别，以便缓存不会混用不同 token 语义。
27. 作为普通 Selection 用户，我希望精确 tokenization 仅覆盖选中 candidates，以便数据集规模不直接决定 tokenization 成本。
28. 作为多模态 workload 用户，我希望 Prepared Dataset 只保存未解析的 Media Locators，以便未选媒体不被下载或拷贝。
29. 作为多模态 workload 用户，我希望选中媒体在 materialization 时被校验、本地化并转换为 Media References，以便打流期间不做远程获取。
30. 作为敏感数据负责人，我希望 Prepared Media Store 属于 Prepared Workload 并与之原子发布和回收，以便媒体生命周期不超出其选择上下文。
31. 作为 Protocol 维护者，我希望选中 workload 在 Preparation 中通过媒体和输入能力校验，以便不兼容数据不会进入 benchmark Attempts。
32. 作为 target 运维人员，我希望可选 Target Preflight 属于 Workload Preparation 且受限，以便可以获得权威 model 身份和 capability 而不污染 benchmark 指标。
33. 作为事实审计者，我希望 Target Preflight 不创建 Logical Request、Attempt 或 result metric，以便 preflight 时延不被计入测试。
34. 作为多 Trial 用户，我希望同一 Selection 只生成一个 Prepared Workload 供所有相关 Trials 只读共享，以便不重复请求级处理。
35. 作为缓存维护者，我希望 Prepared Dataset、Candidate Token Index、Selection 和 Prepared Workload 使用各自完整且版本化的依赖身份，以便 cache hit 能被验证。
36. 作为缓存维护者，我希望任何无法验证不可变身份的 Prepared Workload 退化为 Run-scoped，以便系统不会猜测缓存等价性。
37. 作为敏感数据负责人，我希望准备产物使用私有权限、明确 cache policy、TTL/LRU 和 leases，以便 payload 不会无限期滞留。
38. 作为失败调查者，我希望 Preparation 失败保留脱敏 Preparation Execution 事实并删除未完整 payload 产物，以便可诊断但不泄露数据。
39. 作为 Load Execution 维护者，我希望在第一个 benchmark Attempt 前创建 Run 身份并持久化已签发 Trial plan 与 allocation，以便所有执行事实有稳定归属。
40. 作为密钥管理员，我希望 Protocol client 在 Load Execution 中使用 runtime credentials 构建，以便 credentials 不进入 Execution Plan 或可复用准备产物。
41. 作为 Trial 执行维护者，我希望 Workload Feed 只读取 Prepared Workload 与已分配 rank window，以便打流时不再打开 Prepared Dataset 或 Selection payload source。
42. 作为大规模测试用户，我希望 Workload Feed、prefetch、fact ingestion 和 runtime queues 都有硬上界和背压，以便内存不随数据集或 Attempt 数无界增长。
43. 作为 Protocol 作者，我希望 provider-specific wire encoding 只在 dispatch 时发生，以便 Prepared Workload 保持协议无关且不缓存 HTTP body。
44. 作为 benchmark 用户，我希望每个 Trial 按冻结计划先执行 warmup 再执行 measured phase，以便阶段语义不会被 feed 或 scheduler 重新解释。
45. 作为事实持久化维护者，我希望 fact ingestion 失败使 Load Execution 失败，以便已收到 target response 不会被误当成已完整运行。
46. 作为 Run 状态审计者，我希望 Load Execution 仅在停止 admission、沉淀所有终态、关闭 Feed 和 streams、排空 fact queue 并持久化 Trial/Run 终态后成功，以便成功意味真正 durable。
47. 作为失败恢复维护者，我希望中断 Run 保留部分审计事实但不原地续跑，以便每次重试都有新 Run 身份。
48. 作为安全审计者，我希望 prompt、response body、credentials、authorization headers 和 media bytes 不进入 Persisted Run Facts，以便结果库默认 payload-free。
49. 作为结果处理维护者，我希望 Persisted Run Facts 自包含公式、质量、聚合和诊断所需的所有非 payload 事实，以便 Result Processing 不依赖准备产物。
50. 作为数据保留管理员，我希望 Prepared Dataset 和 Prepared Workload 被删除后仍可重投影、报告和导出，以便结果寿命不绑定敏感缓存寿命。
51. 作为运行监控用户，我希望 Online Observation 可用于进度、健康和临时延迟趋势，以便获得实时可见性。
52. 作为指标消费者，我希望 Online Observation 不能决定正式质量、容量或报告数值，以便未持久化观测不成为权威结果。
53. 作为 Adaptive Sweep 用户，我希望每个新 Trial 只由前一个完整 Trial 的 canonical Result Projection 触发，以便自适应规划不依赖瞬态观测。
54. 作为 Result Processing 维护者，我希望每次投影尝试都有 Projection Execution 身份，以便失败诊断可保留而不发布部分 Result Projection。
55. 作为指标公式维护者，我希望 Result Projection 由 facts identity、projection contract 和 formula version 唯一识别，以便同一输入重试是幂等的。
56. 作为历史结果消费者，我希望新 formula version 或 projection contract 创建共存的新投影，以便旧结果不被覆盖。
57. 作为不完整 Run 调查者，我希望部分 facts 可产生明确标记的 diagnostic projection，以便可以诊断故障但不输出正式性能结论。
58. 作为报告用户，我希望每次 report 都是针对已识别 Result Projection 的独立 Post-process Execution，以便报告失败不改变 Run 或投影。
59. 作为导出用户，我希望每次 export 都有独立身份、状态和脱敏诊断，以便可单独重试交付。
60. 作为远程同步用户，我希望 sync 失败不会将已完成 Run 或 Result Projection 标记为失败，以便外部交付与 benchmark 权威状态独立。
61. 作为阶段接口消费者，我希望每个阶段成功时只返回一个不可变 artifact reference，以便不会误用部分成功对象。
62. 作为失败调查者，我希望类型化阶段错误包含已持久化 execution 或 status identity 与脱敏 diagnostics reference，以便可追踪失败而不暴露 payload。
63. 作为并发运行维护者，我希望三个阶段都暴露 async 契约并在内部管理有界 blocking workers，以便编排器不需要理解 SQLite、tokenizer 或媒体工作的阻塞细节。
64. 作为取消测试使用者，我希望每个阶段负责自身的 cancellation、drain、cleanup 和次要清理失败记录，以便主要失败原因不被覆盖。
65. 作为大数据集维护者，我希望全量 canonical preparation 可以使用 batch-bounded 或 disk-backed 处理，以便 Python 常驻内存不与数据集总量线性增长。
66. 作为迁移维护者，我希望新严格 artifact identity 仅在相应架构决策实现且验收后取代当前 best-effort cache 语义，以便文档不会虚假声称现有代码已具备严格可复现性。

## Implementation Decisions

- 生命周期的顶层流程固定为 `Workload Preparation -> Execution Plan -> Load Execution -> Persisted Run Facts -> Result Processing -> Result Projection -> Post-process Execution`。Adaptive Runs 可以在完整 Trial Load Execution 和 canonical Trial Result Projection 之间交替，但不合并阶段所有权。
- 顶层应用契约为 `WorkloadPreparer`、`LoadExecutor` 和 `ResultProcessor`。接口是 async，每次成功只发布一个不可变引用；失败保留执行或终态身份，不发布部分产物。
- 三个阶段是 application-level deep modules，不是通用 pipeline/DAG，不新增 public preparation/execution/processing TOML wrapper，也不机械重排现有 packages。Dataset、engine、protocol 和 results 能力仍归各自现有领域模块，application 仍是唯一 composition root。
- EffectiveConfig 按领域意图投影为强类型 Preparation Intent、Execution Plan 和 Projection Contract。各阶段不重新解释 raw TOML。
- Workload Preparation 在处理 payload 前创建 Preparation Execution，冻结所有 routes、bindings、contracts、Trial descriptions、warmup plan、adaptive envelope 和 Selection Demand。
- Prepared Dataset 是 Selection-independent 的完整 candidate universe。它覆盖全部 Dataset Selection Scope，自包含 Canonical Workload Records、Workload Candidates、candidate membership 和选择事实，但不是已选 workload 或协议请求批次。
- Canonical validation 始终全量执行。Record Normalizer 产生的任何非预期解析、schema 或执行错误都使准备失败；Selection 不能将这些错误当作被过滤数据。
- Workload Candidate 是 Selection 唯一可定址单元。Independent candidate 包含一条 canonical record；conversation candidate 包含完整、有序的多条 records，Selection 禁止处理 raw canonical-record rank 或部分 turns。
- Workload Construction 是一个配对 adapter，同时拥有 candidate indexing 和 selected materialization。两者不能拆成独立可配置 Plugin seams，并必须共享同一冻结语义与版本身份。
- 删除顶层 Orderer 和 Selector 缝隙。一个 Selection 模块消费 Selection Policy 和 Selection Demand，生产一个 immutable Selection。Policy 包含 predicates、deterministic order、quotas、seeds 和可选 candidate-pool cap；Demand 是由 Trial/warmup/allocation 语义计算的数量。
- Selection Policy 的逻辑语义与物理算法分离。实现可在不改变结果的前提下将策略编译为 streaming early-stop、top-K、external sort、disk-backed relation 或融合查询。
- Selection Demand 从 Trial descriptions、warmup、measured count、concurrency multiplier、reuse/disjoint 和 adaptive envelope 派生。普通数量不得作为 selector limit 重复；candidate-pool cap 仅表达用户显式要求的策略边界。
- Selection 先冻结有序 candidate identities、rank、manifest 和 hash，Selection Allocator 再冻结 Trial 的 warmup/measured allocations。任何短缺在 heavy materialization 之前终止准备。
- Candidate Token Index 是可选、不可变产物，仅在 Selection Policy 需要当前 tokenizer 的精确 token 事实时对全部 candidates 构建。其他策略对选中 candidates 做 selected-only tokenization。
- Media Locator 是 Prepared Dataset 中未解析 canonical source reference。Workload materialization 仅对选中 media 执行 acquisition、hash、bounds 和 Protocol capability validation，并将 Media Reference 与 Prepared Media Store 放入 Prepared Workload。
- Prepared Workload 是 Selection-specific，包含已选且 request-ready 的 protocol-independent inputs，不包含 wire-encoded request bodies。一个 Selection 只物化一个 Prepared Workload，可由多 Trials 共享。
- Target Preflight 是 Workload Preparation 内的可选有界交换，用于权威 model identity、health、capability 或 diagnostics。它的位置由 tokenizer/capability dependency 决定，但必须在第一个 benchmark Attempt 之前，且不产生 Attempt 或 result facts。
- Workload Preparation 最终冻结 Feed Plans 和 Run-specific Execution Plan。Static Feed Plan 属于 Preparation；live Trial-scoped Workload Feed 属于 Load Execution。
- Load Execution 在首个 Attempt 前创建 Run identity，使用 runtime credentials 构建 Protocol client，并持久化已签发 Trial plan 与 allocation。
- Workload Feed 只读取 Prepared Workload 与已分配 rank window。它拥有有界 cursor、prefetch、backpressure、cycle/exhaustion 和 starvation diagnostics，不做 normalization、Selection、media acquisition 或 Protocol compatibility guessing。
- Protocol 在 Attempt dispatch 时执行 wire encoding。Execution Plan、Prepared Workload 和 Persisted Run Facts 都不保存 credentials、authorization headers、complete request bodies、response bodies 或 media bytes。
- Load Execution 将 bounded fact ingestion 视为关键路径。它必须停止 admission，排空或沉淀所有 Logical Request/Attempt 终态，关闭 Feed 与 streams，排空 fact queue，并持久化 Trial 和 Run 终态后才能成功。
- Persisted Run Facts 是自包含、payload-free 的权威执行证据。持久化失败必须使 Load Execution 失败；中断 Run 保留部分审计事实，但永不原地续跑。
- Online Observation 仅用于进度、健康和诊断，不得被 adaptive planning、formal quality 或 reporting API 接受为权威证据。
- Result Processing 只消费 Persisted Run Facts，不重新打开 Prepared Dataset、Selection payload 或 Prepared Workload。所有正式投影必须先验证 facts identity 和 completeness。
- Projection Execution 代表一次处理尝试，Result Projection 仅在成功原子发布后存在。同一 facts、contract 与 formula identity 是幂等的；新 contract 或 formula version 产生共存投影而不覆盖历史。
- Adaptive planning 必须等待完整持久化 Trial facts 的 canonical Result Projection。不完整 Run 只能生成明确标记的 diagnostic projection，不能成为 formal performance conclusion。
- Report、export 和 remote sync 每次创建独立 Post-process Execution，并绑定确切 Result Projection identity。Post-process 失败或重试不修改已完成 Run 或 projection 状态。
- Prepared Dataset、Candidate Token Index、Selection 和 Prepared Workload 仅在每个依赖都有完整、可验证、版本化 identity 时才可复用。身份不匹配时重建或失败，永不猜测等价。
- Sensitive Preparation Artifacts 使用私有访问、明确 cache policy、TTL/LRU、leases、原子发布和 payload-free diagnostics。Preparation 失败保留小型脱敏 execution record，并删除未完整 payload stores。
- 严格 artifact identity 是目标设计，在 ADR-0052 被接受并实现后才取代 ADR-0048 和 ADR-0050 描述的当前 best-effort cache 与 operational-precondition 语义。迁移前不声称现有 cache 已提供严格可复现性证明。

## Testing Decisions

- 好测试从最高稳定缝隙验证可观测行为、不可变 artifact identities、持久化状态、错误语义、安全边界和资源上界，不绑定私有 helper 调用、SQL 表布局、临时文件名或具体物理 Selection 算法。
- 主要测试缝隙是 `WorkloadPreparer`、`LoadExecutor` 和 `ResultProcessor`。仅在需要隔离 artifact 合同时直接测试 Prepared Dataset、Selection、Prepared Workload、Persisted Run Facts 和 Result Projection。
- Workload Preparation 测试必须证明全量数据语义：未选中的无效记录仍使准备失败，Prepared Dataset 包含完整 canonical records 和 candidate membership，且后续不重新打开 source。
- Selection 验收覆盖 predicates、deterministic multi-key ordering、stable tie-breaker、quotas、seeds、candidate-pool cap、derived demand、reuse/disjoint、warmup/measured isolation、identity/hash 和 shortfall diagnostics。
- Conversation 验收必须证明 Selection 只能选择完整 candidate，不会按 raw records 或 turn rank 切断对话。
- 重型工作边界测试使用足够大的数据集选择 1000 个 candidates，证明仅这些 candidates 被 request/session/turn materialization、selected-only tokenization、media localization 和 Protocol capability validation。
- Demand/allocation 测试覆盖 single Trial、fixed Sweep、Adaptive Sweep envelope、warmup、measured quantity、concurrency multiplier 和 reuse/disjoint，并证明任何数据短缺在 materialization 或 target benchmark request 前失败。
- Tokenizer 测试必须区分两条路径：token-based policy 产生并按精确 identity 复用全量 Candidate Token Index；普通 policy 不产生全量 index，只 tokenizes selected candidates。
- Prepared Workload 合同测试证明同一 Selection 对应一个 workload，多个 Trials 只读共享，Media Locators 仅在选中后转为经验证 Media References，且不包含 wire body。
- Target Preflight 测试验证其有界、可取消且不创建 Logical Request、Attempt、measured fact 或 result metric。
- LoadExecutor 测试验证 Workload Feed 只打开 Prepared Workload，按冻结 rank window 提供 warmup/measured units，并且不访问 Prepared Dataset 或 Selection payload source。
- Load Execution 失败测试覆盖 fact ingestion failure、feed failure、protocol failure、cancellation、drain failure 和 cleanup failure，并证明只有 facts 与终态 durable 后 Run 才成功。
- 中断 Run 测试证明部分 facts 保留为审计证据，重试创建新 Run identity，且原 Run 不原地续跑。
- Adaptive 验收执行完整 Trial，持久化事实，产生 canonical Trial Result Projection，然后才规划下一 Trial；任何 Online Observation 都不能代替该投影。
- ResultProcessor 测试验证相同 facts、contract 与 formula version 幂等返回同一 projection，新 contract 或 formula version 创建共存投影且不改写历史。
- Projection 原子性测试验证失败 Projection Execution 仅保留脱敏尝试状态，不发布部分 Result Projection。
- Post-process 测试对 report、export 和 remote sync 分别创建独立执行，证明任一失败或重试都不改变 completed Run 或 Result Projection status。
- 数据保留验收在删除全部 Sensitive Preparation Artifacts 后执行 reprojection、report 和 export，证明 Persisted Run Facts 真正自包含且 payload-free。
- 身份与 cache 测试对 source、route/binding、normalization、construction、tokenizer、Selection Policy、Selection Demand、Protocol capability、media content 和 formula contract 分别造成 mismatch，证明系统只重建或失败，不猜测等价。
- 资源上界测试观测 canonical preparation batches、Selection 临时状态、materialization queues、feed prefetch、fact queues 和 Result Processing queries，证明内存、队列和 worker 数量受配置或固定上界约束。
- 测试优先复用仓库已有的 dataset preparation、selection allocation、feed bounds、Trial phase execution、fact ingestion、adaptive sweep、reports、cache lifecycle 和 memory-bound patterns，避免为私有内部重新创建低层测试缝隙。
- 最终应包含少量 application-level 完整流程验收，覆盖 ordinary Run、fixed Sweep、Adaptive Sweep、multimodal Selection、失败恢复与 preparation-artifact expiry。

## Out of Scope

- 实现通用可配置 pipeline、DAG engine 或公开的 preparation/execution/processing TOML wrappers。
- 仅为了命名一致而机械移动 datasets、engine、protocols、results 或 application packages。
- 将 Workload Construction 拆分为可独立配置的 Indexer 和 Materializer Plugins。
- 保留顶层 Orderer 或 Selector Plugin seams，或增加只表达过滤的通用 `filter` Plugin seam。
- 在读取或规范化前使用 Selection 截断 Dataset Selection Scope，或允许 Selection 隐藏无效 source records。
- 在对话内对 turns 独立排序或选择。
- 把协议编码的 HTTP body、runtime credentials、response body 或 media bytes 存入 Prepared Workload、Execution Plan 或 Persisted Run Facts。
- 允许 Workload Feed 读取 Prepared Dataset、Selection relation 或 source payload，或在打流期间规范化、Selection、下载媒体。
- 将 Online Observation 用于 adaptive planning、正式质量结论或最终报告。
- 原地续跑中断 Run，覆盖已存在 Result Projection，或让 post-process failure 改写 Run/projection status。
- 让 Result Processing 读取 prompt、response payload、Prepared Dataset、Prepared Workload 或敏感 media store。
- 承诺无法由完整不可变 dependency identities 证明的跨 Run Prepared Workload 缓存复用。
- 在相关 ADR 实现并验收前，将目标严格 identity 描述为当前已实现行为。
- 在本 spec 中选择新的 dataset format、Dataset Compatibility Profile、Protocol provider、metric formula、report layout、export format 或 remote sink。
- 在本 spec 中创建 implementation tickets；后续应单独按可验收的 tracer-bullet 依赖边拆分。
- 在未获得用户明确请求时创建 commit、push 或 pull request。

## Further Notes

- 本规格汇总了本轮架构讨论中已确认的决策，并使用项目领域词汇中的 Workload Candidate、Selection Policy、Selection Demand、Selection、Prepared Dataset、Prepared Workload、Persisted Run Facts、Result Projection 和 Post-process Execution 语义。
- ADR-0051、ADR-0052 和 ADR-0053 目前仍是 proposed，目标设计也不代表相应类型、schema 或接口已存在。实现必须对照 current-to-target gap 逐步建立 immutable contracts，再收缩旧路径。
- ADR-0052 被实现并接受后将取代 ADR-0048 和 ADR-0050 的准备缓存决策。在此之前，当前 best-effort Prepared Dataset cache 和不提供可复现性证明的语义仍是现状，不得由目标文档静默改写。
- 已确认的测试 seams 是 `WorkloadPreparer`、`LoadExecutor` 和 `ResultProcessor`；只在有必要时直接验证 Prepared Dataset、Selection、Prepared Workload、Persisted Run Facts 和 Result Projection artifacts。
- 该迁移会改变 Prepared Dataset 的当前含义、Selection 接口、Feed 数据源、准备缓存身份以及投影/后处理状态权威，应被视为架构迁移而非一次类型重命名。
