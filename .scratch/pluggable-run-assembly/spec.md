# Pluggable Run Assembly Specification

**Status:** ready-for-agent

## Problem Statement

作为 LLM 推理服务的压测操作者和工具维护者，我希望 `perf-benchmark` 像一辆可装配
的汽车：Run 生命周期、资源上界、事实持久化和指标口径是不变的底盘，数据读取、
记录格式、选择、排序、预热、负载、协议、展示、导出和远程投递则是运行前装配的部件。

当前实现已经拥有分类 Registry、冻结 `ComponentGraph`、磁盘型 prepared dataset/Selection、
统一 `LoadEngine`、protocol/middleware/observer Registry 和 canonical SQLite 事实库，但装配关系尚未
统一。多个具体行为仍以平铺字段、条件分支或相互绑定的方式出现：Reader 与 Adapter 没有
统一配置形状；Selector 同时承担过滤、rank 和最终数量；Sweep Planner 拥有 Measured Unit
数量和 reuse/disjoint 分配；warmup 复用正式数据，first-turn warmup 还会把状态传入
measured Session；length-pair Sweep 把输出 token 当成数据过滤条件；结果展示与导出也没有
以一致的 Slot/Plugin 语义暴露。

这些模糊责任使新增一种数据格式、预热策略或导出方式时容易穿越多层，也使相同配置、
seed 和依赖是否产生同一数据选择与运行事实难以完整证明。用户需要的不是一个无类型通用
Hook manager，而是一条固定主流程上数量有限、责任清楚、强类型、可追溯的 Slot。

## Solution

建立“固定底盘 + 强类型 Slot + 冻结 Plugin”的 Run 装配架构。每个契约类型以 `Slot`
结尾，每个内建实现以 `Plugin` 结尾。TOML 的业务路径表示 Slot，`kind` 表示绑定的
Plugin，其余字段由该 Plugin 的严格 Pydantic 模型解释。单绑定 Slot 使用 TOML table，
有序多绑定 Slot 使用 array of tables。

Run 在任何网络请求前完成配置校验、Plugin catalog 冻结、`ComponentGraph` 冻结、
target/tokenizer preflight、prepared dataset 发布、Trial 规划、Selector/Orderer 执行、数据数量校验
和 warmup/measured 分配。Reader、Adapter、Transform 和 Builder 使用流式/批量算法；Selector 链、
Orderer 和 Allocation 使用 SQLite relation 和 rank reference；任何步骤都不在 Python 内存中
物化全量 workload unit。

可变行为被分配到数据准备、Trial 规划、Selection、Orderer、Warmup、Workload Controller/
Policy、Protocol、Request Middleware、Response Observer、Reporter、Exporter 和 Result Sink Slot。
配置解析、prepared/Selection 原子性、warmup/measured 排他、runtime lifecycle、canonical SQLite
事实、指标公式、脱敏和资源上界保持固定。内部事件分发机制保留，但不公开
`EventSubscriberSlot`。

实施采用 tracer-bullet 小步迁移和一次对外切换。最终版本同时启用新 TOML、
Slot/Plugin 类型名、Registry category 和 manifest category；旧配置、别名、category 和兼容
facade 不保留。

## User Stories

1. 作为配置使用者，我希望 TOML 路径直接表示业务 Slot，以便从上到下读懂 Run 是如何装配的。
2. 作为配置使用者，我希望 `kind` 明确选择 Plugin，以便不需理解通用 Hook manager。
3. 作为配置使用者，我希望未知字段、错误类型和不合理组合在 Pydantic 解析阶段失败，以便不会运行到深层才发现错误。
4. 作为配置使用者，我希望跨字段错误显示精确路径和冲突数值，以便直接修改配置。
5. 作为数据集使用者，我希望 JSON、JSONL、Directory、CSV、XLSX、Arrow、Parquet、HuggingFace 和 synthetic source 只决定物理读取方式。
6. 作为数据集使用者，我希望 ShareGPT、Loogle、OpenQA 和 OpenAI Messages 只决定记录内部语义。
7. 作为 Plugin 作者，我希望 Reader 与 Adapter 正交，以便新物理格式不需复制数据集 schema 逻辑。
8. 作为数据管道维护者，我希望 Transform 只做单记录变换，以便内存不随数据集增长。
9. 作为 Session 压测用户，我希望 Builder 负责构建 Conversation Trace 并保持 Turn 因果顺序。
10. 作为大数据集用户，我希望完整 source 以有界内存准备，以便 10 万或更多记录不会被加载到全量 list。
11. 作为选择规则作者，我希望 `SelectorSlot` 支持按配置顺序绑定多个 Plugin。
12. 作为选择规则作者，我希望 Selector 能过滤、设置中间 limit、实施每组 quota 或产生稳定 priority/rank。
13. 作为选择规则作者，我希望每个 Selector 只接收和输出磁盘 relation，以便不物化全量 candidate。
14. 作为诊断使用者，我希望每个 Selector 记录 `before_count` 和 `after_count`，以便知道数据在哪一阶段变少。
15. 作为诊断使用者，我希望候选数低于显式需求时先警告并继续完成 Selector 链，以便得到完整前后数量。
16. 作为压测操作者，我希望最终数据不足在任何 HTTP 请求前失败。
17. 作为压测操作者，我希望错误列出 Trial、输入 token 条件、每个 Selector 数量、warmup/measured 需求和缺口。
18. 作为排序规则作者，我希望 `OrdererSlot` 只产生确定的最终顺序，不改变已选集合。
19. 作为排序规则作者，我希望多排序键通过一个 Composite Orderer 声明，以便优先级和平局规则清楚。
20. 作为可复现性审计者，我希望 Orderer 最终追加 `unit_id` 作为稳定 tie-breaker。
21. 作为 Trial 规划者，我希望 Single 和 Sweep 共用 `TrialPlannerSlot`，以便主流程不识别分支实现。
22. 作为 Sweep 用户，我希望 fixed 和 adaptive 是同一 Sweep Plugin 的两种 mode，以便配置不重复。
23. 作为 Adaptive Sweep 用户，我希望 `concurrencies` 表示初始搜索点，以便动态 Trial 仍可追溯。
24. 作为配置使用者，我希望省略 `[trials]` 时显式展开为 Single Trial Plugin。
25. 作为选择配置使用者，我希望 `selection.measured_count` 使每个 Trial 使用固定正式数量。
26. 作为 Sweep 用户，我希望 `selection.measured_count_multiplier` 使正式数量等于 Trial 并发数乘倍数。
27. 作为 Adaptive Sweep 用户，我希望动态并发的数量直接使用倍数公式，以便不再维护数组和插值。
28. 作为选择配置使用者，我希望数量字段互斥，且都省略时默认使用 `all`。
29. 作为 Sweep 用户，我希望 `selection.measured_allocation` 选择 `reuse` 或 `disjoint`。
30. 作为安全默认使用者，我希望 Measured Unit 在多 Trial 间默认 `disjoint`。
31. 作为对比压测用户，我希望显式 `reuse` 时不同 Trial 可以复用同一 Measured Unit。
32. 作为数据审计者，我希望 Trial Planner 只输出 Trial 描述，不再计算 rank range。
33. 作为数据审计者，我希望固定 Selection Allocator 统一计算数量、reuse/disjoint、rank reference 和数据充足性。
34. 作为数据审计者，我希望每个 Trial 保存 warmup/measured count、rank reference 和 unit-ID hash。
35. 作为 Adaptive Sweep 用户，我希望在任何请求前按最坏搜索路径校验数据预算。
36. 作为 Adaptive Sweep 用户，我希望 warmup 池和 measured 池预先互斥，Trial 产生后再按需领取。
37. 作为数据审计者，我希望 Adaptive 未走到的预留 Unit 保持未使用，以便不会隐式混入 measured。
38. 作为预热配置使用者，我希望 `WarmupPlannerSlot` 支持 disabled、request-count、request-ratio 和 first-turn。
39. 作为独立请求压测用户，我希望默认用 1 条、1 并发 request warmup。
40. 作为 Session 压测用户，我希望默认用 1 个独立 Session、1 并发的 first-turn warmup。
41. 作为 Sweep 用户，我希望每个 Trial 独立分配默认 warmup。
42. 作为预热用户，我希望可配置 warmup 数量和 warmup 最大并发。
43. 作为数据审计者，我希望任何 Warmup Unit 在整个 Run 中都不能成为 Measured Unit。
44. 作为数据审计者，我希望不同 Trial 的 Warmup Unit 也不重叠。
45. 作为 Session 压测用户，我希望 first-turn warmup 使用独立 Session cohort，完成后丢弃。
46. 作为 Session 压测用户，我希望 warmup 输出不传入 measured Session context。
47. 作为指标消费者，我希望 warmup request、Attempt 和 Session 事实以 `phase=warmup` 持久化。
48. 作为指标消费者，我希望 warmup 事实不进入 measured 指标和质量判定。
49. 作为预热用户，我希望任一 warmup 请求失败时当前 Trial 失败。
50. 作为 ratio warmup 用户，我希望显式 measured `M` 时 warmup 数量为 `ceil(M * ratio)`。
51. 作为 ratio warmup 用户，我希望 measured `all` 时选取满足 `M + ceil(M*r) <= eligible` 的最大 `M`。
52. 作为 length Sweep 用户，我希望 `[input_tokens, output_tokens]` 保留现有配置形式。
53. 作为 length Sweep 用户，我希望 input token 只是 prepared-data 筛选条件。
54. 作为 length Sweep 用户，我希望 output token 只覆盖 Trial 请求的 `max_tokens`，不参与数据过滤。
55. 作为 length Sweep 用户，我希望未配置输出覆盖时保留请求原有输出上限。
56. 作为预热用户，我希望 warmup 和 measured 使用同一 Trial 的输入条件和输出覆盖。
57. 作为 workload Plugin 作者，我希望 Plugin 只读 immutable snapshot 并返回强类型 command。
58. 作为 runtime 维护者，我希望 queue、timer、Session map、task、Attempt 和事实发布仍由固定 `LoadEngine` 拥有。
59. 作为协议 Plugin 作者，我希望 Protocol、Request Middleware 和 Response Observer 保持各自独立契约。
60. 作为运行审计者，我希望 Plugin catalog 和 Run `ComponentGraph` 在执行前冻结。
61. 作为运行审计者，我希望 Plugin name、version、规范化配置、顺序和 criticality 进入 manifest。
62. 作为安全审计者，我希望 Plugin 配置、diagnostics 和 provenance 不包含 prompt、response 正文或 secret。
63. 作为结果使用者，我希望 canonical SQLite 事实存储无法被 Plugin 关闭、替换或重定义。
64. 作为指标使用者，我希望公式、公式版本和质量投影继续从事实重算。
65. 作为 CLI 用户，我希望 Console Reporter 在 `run` 完成并提交指标后自动执行。
66. 作为 Run 配置用户，我希望 TOML 中的 Exporter Plugin 在测试完成后按顺序自动执行。
67. 作为 post-run 用户，我希望 `export` 命令仅通过 `--db`、Run/Trial 范围、`--format` 和 `--output` 等 CLI 参数导出已有事实。
68. 作为 post-run 用户，我希望 `export` 不支持 `--config`，以便不混合 Run TOML 与显式 CLI 来源。
69. 作为导出审计者，我希望每次 Exporter 执行记录 Plugin、版本、配置、产物路径、哈希和状态。
70. 作为远程同步用户，我希望 Result Sink 只在 benchmark 热路径后消费已提交事实。
71. 作为底盘维护者，我希望在线指标和 SQLite 事实写入保持不可关闭的内部消费者。
72. 作为配置使用者，我希望不暴露 `EventSubscriberSlot` 或 `results.subscribers`，以便必需事实不会被误关闭。
73. 作为发布维护者，我希望 CLI、TOML、schema、Docker、Helm 和文档在同一对外切换中使用新契约。
74. 作为配置使用者，我希望旧字段和未知 category 直接失败并提示新路径，以便不存在隐式兼容。
75. 作为维护者，我希望交付后不存在旧配置别名、旧 Registry category 或临时 translation facade。
76. 作为构建维护者，我希望本轮只使用项目内建 Plugin Registry，以便不引入环境扫描和第三方加载不确定性。
77. 作为可复现性审计者，我希望相同 source、配置、seed、Plugin version 和 tokenizer fingerprint 产生同一 Selection 和 allocation identity。
78. 作为大数据集维护者，我希望 prepared、Selector、Orderer、Allocator 和 feed 的 Python 内存不随数据集总量线性增长。
79. 作为测试作者，我希望从严格配置、Selection 产物、Trial phase 和 canonical SQLite 这些稳定 seam 验证行为。
80. 作为维护者，我希望每个 tracer-bullet 从可观测行为测试开始，迁移完整垂直切片并删除被替代路径。

## Implementation Decisions

- 契约类型统一以 `Slot` 结尾，内建实现统一以 `Plugin` 结尾。`PluginSpec`
  表示 catalog 定义，`PluginBinding` 表示 Run 绑定，`ComponentGraph` 保存冻结有序绑定。
- TOML 路径是 Slot，`kind` 是 Plugin。配置不增加通用 `slot`/`plugin` 字段。单绑定
  使用 table，多绑定使用有序 array of tables。所有默认在 Run 前展开为实际 binding。
- 数据准备 Slot 是 `DatasetReaderSlot`、`RecordAdapterSlot`、`DatasetTransformSlot` 和
  `WorkloadBuilderSlot`。Reader 处理物理载体，Adapter 解释记录 schema，Transform 做单记录变换，
  Builder 构建 Independent Request 或 Conversation Trace。
- `dataset.adapter` 必须显式配置。`dataset.reader` 可由文件、目录或显式非文件 source 严格推导；
  `dataset.builder` 可由 workload capability 解析。Transform 按配置顺序冻结。
- prepared dataset 仍是完整 source 的原子、指纹化、可缓存磁盘产物。不增加
  `dataset.source_limit`，不使用全量 list/DataFrame。
- `TrialPlannerSlot` 只绑定 `SingleTrialPlannerPlugin` 或 `SweepTrialPlannerPlugin`。Sweep 内部
  `mode` 是 `fixed | adaptive`，默认 `fixed`。Adaptive 使用同一 `concurrencies` 作为初始搜索点。
  删除 `auto_tune`、独立 Adaptive Plugin 和 `units_per_trial`。
- `SelectorSlot` 支持 0..N 有序 Plugin。每个 Plugin 在固定 Selection workflow 管理的 SQLite
  candidate relation 上运行，必须保留 `unit_id`，可过滤、limit、quota 或产生 priority/rank，
  但不拥有最终 measured 数量。
- Selector 链执行每一步后持久化 Plugin identity、顺序、配置、`before_count` 和
  `after_count`。中间数量低于需求时警告，但继续完成链以生成完整诊断；最终不足则在任何网络请求前失败。
- `OrdererSlot` 只绑定一个 Plugin。多键排序使用 `CompositeOrdererPlugin`，排序键按声明顺序
  组成全序，固定追加 `unit_id` tie-breaker。Orderer 不改变候选集。
- `selection.measured_count` 是正整数或 `all`；`selection.measured_count_multiplier` 是正整数。
  两者互斥，都省略时默认 `all`。倍数模式只支持 Sweep fixed-concurrency workload，有效数量
  为 Trial concurrency 乘 multiplier。删除数组和数量线性插值能力。
- `selection.measured_allocation` 是 `reuse | disjoint`，默认 `disjoint`。它只约束
  Measured Unit 之间的复用。多 Trial 下 `all + disjoint` 在配置解析阶段拒绝。
- Selection Allocator 是固定底盘模块，不是 Slot。Trial Planner 只输出 Trial description；
  Allocator 读取 description、Selector/Orderer 产物、数量、warmup 需求和 measured allocation，
  产生冻结 warmup/measured allocation reference。Feed 不解释分配配置。
- Allocator 先从有序 candidate 中分配全 Run 互斥的 Warmup Unit，再从剩余顺序分配
  Measured Unit。它校验 unit identity、重复、rank 范围、数据充足性和 allocation hash。
- Adaptive Sweep 在任何网络请求前计算最坏搜索路径。warmup 预算是路径中 warmup
  数量之和；measured `reuse` 预算是任一可能 Trial 的最大值，`disjoint` 预算是路径
  数量之和。两池互斥，实际 Trial 产生后按需领取，未使用预留 Unit 不转入 measured。
- `WarmupPlannerSlot` 内建 disabled、request-count、request-ratio 和 first-turn Plugin。request
  Plugin 只支持 Independent Request，first-turn 只支持 Session。本轮不新增 staircase。
- 未配置 warmup 时，Independent Request 展开为 count=1/concurrency=1 request warmup；Session
  展开为 count=1/concurrency=1 first-turn warmup；Sweep 每个 Trial 都分配自己的默认 warmup。
- first-turn warmup 为每个 Trial 分配独立 Session cohort，每个 Session 只发送首 Turn。
  完成后丢弃 cohort，删除 first-turn state handoff 和 `append-actual-output` 限制。
- Warmup Unit 在整个 Run 中不能是任何 Measured Unit，不同 Trial 的 Warmup Unit 也不重叠。
  warmup 事实以 `phase=warmup` 持久化，但不进入 measured 指标或质量判定。
- `length_pairs` 保留 `[input_tokens, output_tokens]` 形式并只属于 fixed Sweep。input 是每个 Trial
  的 prepared-data 筛选条件；output 不过滤数据，而是覆盖 warmup/measured 请求的 `max_tokens`。
  未配置输出覆盖时保留原请求上限。Adaptive 与 length pair 组合仍禁止。
- `WorkloadControllerSlot` 及 arrival、admission、ready-selection、think-time、context 和 error
  policy 保持强类型。Plugin 只读 immutable snapshot 并返回封闭 command；`LoadEngine` 仍拥有
  runtime state、clock、queue、timer、task、Attempt、phase、cancellation、drain 和 cleanup。
- `ProtocolClientSlot`、`RequestMiddlewareSlot` 和 `ResponseObserverSlot` 保持分类 Registry 和 capability
  preflight。Adapter 可产生的 input kind 必须是 Protocol 接受 kind 的子集。
- canonical SQLite 事实、schema、指标公式、公式版本、投影事务和质量判定不是可替换
  Slot。内部 event publisher 保留 mandatory online-metrics 和 SQLite consumers，不公开
  `EventSubscriberSlot` 或 `results.subscribers`。旧 first-turn-state subscriber 删除。
- `ReporterSlot` 在 Run 完成并提交指标后按 TOML 顺序自动执行。
  `ExporterSlot` 有两个入口：`run --config` 在测试后按 `results.exporters` 顺序自动执行；
  显式 `export` 只使用 CLI 参数，不支持 `export --config`。两者复用同一 Plugin Registry。
- Exporter 和 Result Sink 只读已提交 canonical facts。每次导出持久化 Post-process Execution
  identity、Plugin version、有效配置、产物路径、hash、status 和脱敏诊断。
- 配置、Plugin catalog、`ComponentGraph`、prepared dataset、Selection、Trial allocations 和 Run manifest
  均在相应执行前深冻结。Plugin 不得在 Trial 运行期动态替换。
- Run manifest/effective config 记录 Slot、Plugin、version、规范化配置、顺序、criticality、
  graph hash、Selector 数量、Allocation identity、Trial input/output 条件、warmup/measured facts 和
  tokenizer/dependency fingerprint。
- 实施不保留旧 TOML、旧字段、旧 Slot/category 别名或公开 translation facade。旧配置
  在 Pydantic 解析阶段使用精确新路径建议失败。内部过渡 adapter 可仅在实施期存在，交付前删除。
- 对外切换原子同步 CLI、TOML、schema export、全部 docs/examples、Docker 和 Helm 行为。不修改
  Python 依赖或 `uv.lock`。
- 本轮不实现 Python entry-point discovery。所有 Plugin 由项目内建分类 Registry 显式注册，
  bootstrap 后冻结。
- 实施按 tracer-bullet 切片推进：新严格配置与绑定；数据准备 Slot；Selector/Orderer；
  Trial Planner 与 Selection Allocator；Warmup；runtime/protocol 装配；Reporter/Exporter/Sink；一次对外收缩和验收。

## Testing Decisions

- 好测试通过最高稳定 seam 验证可观测行为、磁盘产物、持久化事实、冻结 identity、资源上界和错误语义，不断言私有 helper 调用或具体 SQL 布局。
- 配置主要通过 canonical TOML loader/`EffectiveConfig` seam 测试。覆盖每个 Slot cardinality、
  discriminated Plugin config、默认 binding 展开、未知字段、互斥字段、capability 失配、精确路径和旧配置拒绝。
- Dataset Reader/Adapter/Transform/Builder 通过 prepared dataset 产物测试。相同 source/config/
  tokenizer/Plugin version 产生同一 fingerprint；不同物理格式与记录 schema 可正交组合。
- Selector/Orderer 的主要 seam 是 disk-backed Selection workflow。测试多个 Selector Plugin 顺序、
  relation 输入输出、limit/quota、before/after counts、warning/final failure、Composite Orderer、tie-breaker、
  seed 确定性和 immutable manifest。
- Selection 大数据测试使用递增 prepared SQLite 数据，证明 Python 常驻内存只与 batch、
  SQLite temp state 和配置上界相关，不使用 `list(...)`、DataFrame 或整表读取生成断言。
- Trial Planner 通过冻结 Trial description 测试 Single、fixed Sweep、Adaptive seed/search 和 length-pair
  组合。不在 Planner 测试中断言 rank allocation。
- Selection Allocator 通过有序 candidate relation 与冻结 allocation reference 测试。覆盖固定数量、
  concurrency multiplier、all、reuse/disjoint、默认 disjoint、warmup/measured 全 Run 排他、
  Adaptive 最坏预算、数据不足诊断、rank reference 和 unit-ID hash。
- Warmup 主要通过 Trial phase execution seam 和 temporary SQLite 测试。覆盖 disabled、request-count、
  request-ratio、first-turn、默认策略、并发上限、失败传播、独立 Session cohort、无 state handoff、
  warmup 事实持久化和 measured projection 排除。
- Application-level 测试从 canonical Run seam 覆盖配置到 prepared、Selection、Allocation、warmup、
  measured、projection、Reporter/Exporter 和 cleanup 的少量完整场景。所有数据不足场景必须证明未发出 HTTP 请求。
- length-pair 测试分别断言 input token 筛选与 output `max_tokens` 覆盖。仅 output 不同的
  Trial 不应因 prepared output metadata 不同而被过滤。
- ComponentGraph/manifest 测试断言 Slot/Plugin category、版本、规范化配置、顺序、criticality、
  deep freeze 和 hash。运行期替换 Registry 或 Plugin 必须失败。
- Reporter/Exporter 通过 canonical SQLite query seam 测试。`run --config` 验证 TOML Exporter 顺序自动执行；
  `export` 验证 CLI-only 参数、不接受 `--config`、多 Run/Trial scope、产物和 Post-process Execution 事实。
- 内部 event publisher 测试 mandatory metrics/SQLite consumer 的背压、失败和 cleanup，但不测试或暴露
  公开 EventSubscriber Plugin 配置。
- 迁移合同测试扫描 production imports、schema 和 examples，确保不存在旧类型名、旧 Registry
  category、旧 TOML 字段或公开兼容 facade。
- 每个 ticket 采用 red-green-refactor，至少运行 focused pytest、Ruff、compileall 和
  `git diff --check`。最终验收运行 `uv lock --check`、完整非 E2E pytest、Ruff、compileall、schema 导出、
  docs/example validation 和 diff check。
- Docker、真实模型、网络、MySQL 和 E2E 不默认运行；如需运行，必须按项目边界另行获得用户确认。
- 全部 tickets 完成后执行 Standards/Spec 双轴 code review，规格轴以本文为准，所有 blocking
  finding 在最终验收前修复。

## Out of Scope

- 实现 staircase warmup。
- 增加 dataset source limit 或在读取阶段截断完整 source。
- 保留旧 CLI/TOML、旧类型名、旧 manifest category、旧 first-turn context handoff 或兼容别名。
- 保留 `units_per_trial` 数组或 Adaptive 数量插值。
- 把 canonical SQLite 事实库、指标公式、投影事务、脱敏或资源限制做成可替换 Plugin。
- 公开 `EventSubscriberSlot` 或允许用户关闭 online metrics/SQLite fact consumers。
- 允许 Plugin 直接修改 scheduler state、runtime queue、timer、task、Session map 或 persistence state。
- 使用可变 dict context 的通用 Hook manager。
- 实现仓库外 Python entry-point discovery、环境扫描或第三方 Plugin 兼容协议。
- 新增数据集格式、Adapter、workload mode、protocol、warmup 策略、指标、报告列、导出格式或远程 Sink 能力。
- 修改 canonical SQLite schema、持久化事实字段、指标口径、公式版本或报告列语义。
- 修改 tokenizer 匹配策略、prepared cache identity 或远程访问范围。
- 修改 Python 依赖、`uv.lock`、Docker 基础镜像、Helm 默认资源或发布产物布局。
- 使用 Docker、真实模型、网络、MySQL 或真实容器 E2E 作为本地默认完成条件。
- 创建 commit、tag、push 或 PR，除非用户另行明确要求。

## Further Notes

- 本规格汇总了本线程中通过 `grill-with-docs`/架构访谈逐项确认的全部决策，并以
  项目 `CONTEXT.md` 中 Eligible Unit、Warmup Unit 和 Measured Unit 的领域语义为准。
- 测试 seam 已在规格形成前确认：canonical config parser、prepared/Selection 磁盘产物、
  Selection Allocator、统一 Trial phase 与 canonical SQLite query/post-process。
- 当前工作树中已有一个探索性 `SelectionAllocator`、`SelectionConfigModel` 和少量单元测试。
  它们只证明数量、倍数和 rank range 契约可行，不是最终界面；后续 ticket 必须对照本规格
  保留、改写或删除，不得把探索代码当成已完成迁移。
- 内部实现采用小步扩展和收缩，但对外只在全部契约同步完成后切换。最终 production
  不得同时暴露旧新两套配置或常驻适配。
- 本 spec 是 `.scratch/pluggable-run-assembly/` 本地 tracker 中的 parent issue，下一步必须使用
  `to-tickets` 拆分 blocking edges 明确的 tracer-bullet tickets，不直接从 parent spec 继续扩大代码。
