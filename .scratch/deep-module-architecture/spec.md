# Deep Module Architecture Refactor Specification

Status: resolved

## Supersession

The later pluggable-run-assembly contract replaces warm-state handoff with isolated warmup and
measured cohorts. First-turn warmup proves readiness without transferring response-derived context;
this avoids hidden cross-cohort state while preserving disjoint Selection facts.

## Problem Statement

统一 LoadEngine 调度契约已经落地并通过完整非 E2E 验收，但若干高变化、高风险职责仍分散在
宽接口、薄映射和调用方编排中。Trial runtime 的状态转换、引用记账、内存上限与清理知识仍被
主循环直接操作；五种 workload mode 的解析知识分散在多组 mapping、宽松中间对象和属性校验
中；Prepared dataset 的 Selection 到 runtime 输入之间由 cursor、adapter、application 和 engine
共同管理边界、线程隔离、diagnostics 与 close 生命周期；SQLite 结果事实、Trial projection 和
Post-process Execution 通过一个宽 store facade 暴露大量顺序约束；request warmup、first-turn
warmup 与 measured phase 又分别重复组装 feed、policy、engine、publisher、persistence 和 cleanup。

这些结构目前行为正确，却要求维护者同时理解多个模块的内部顺序才能安全修改一项能力。状态
释放或失败优先级的遗漏可能破坏有界内存；mode mapping 的重复可能让 policy identity、binding
顺序和运行语义漂移；projection 顺序的分散可能留下不完整 Trial；phase 编排的重复可能让 warmup、
sweep、remote sync 与 measured semantics 出现细微差异。大量针对私有集合、宽 facade 或 orchestration
细节的测试还会把实现锁定在当前形状，而不是保护外部行为。

用户需要在严格保持现有产品契约的前提下深化这些模块：把复杂性收入少数稳定接口，让每项
生命周期、边界和失败语义有唯一所有者；继续保证大数据下内存有界、相同输入与 seed 可复现、
prepared dataset 与 Selection 可追溯、运行事实完整持久化，并保持 CLI、TOML、Docker、Helm、
报告和远端同步行为不变。

## Solution

以五个 deep module 对现有实现做行为等价的内部重构，并按依赖顺序逐步交付：先深化 Trial
runtime ownership，再深化 scheduling resolution，然后建立 Prepared workload feed，再拆分
persisted-fact projection，最后用统一 Trial phase execution 收口 application 编排。依赖顺序固定为
`1 → 2 → 4 → 5 → 3`，使最终 phase module 直接消费已经稳定的 runtime、composition、feed 与
persistence seams。

Trial runtime module 在 `LoadEngine.run_trial(...)` 之下拥有 Independent 与 Session 两种私有状态
变体，集中处理 runtime collections、状态转换、不变式、count/MB bounds、引用记账、cleanup 和
final snapshot。LoadEngine 继续拥有 monotonic clock、deterministic tick order、policy invocation、
event publishing、drain 与 cancellation，因此现有 scheduling contract 不变。

Scheduling resolution module 继续以 `resolve_trial_input(...)` 为主要外部 seam。五种 workload mode
各由一个 typed mode adapter 负责最小的 mode-specific mapping；深 resolution module 统一拥有 registry
lookup、binding order、同步 compatibility validation、limits、normalized identity、policy construction
和 manifest inputs。迁移为原子替换，不保留永久 `PolicyParts` compatibility path，也不重设计 runtime
policy interface。

Prepared workload feed 从冻结的 Selection 和 frozen feed plan 创建，只提供 async-only runtime
interface。它统一拥有 rank window、cycle、count/MB bounds、SQLite read-only cursor、线程隔离、
diagnostics snapshot 与 close lifecycle。生产使用 SQLite adapter，测试使用 in-memory adapter；
application 不再持有 raw cursor，LoadEngine 仅保留轻量 defensive invariant。

Persisted-fact projection 保留一个 canonical schema/connection authority，但取消永久宽
`SqliteResultStore` facade。内部形成三个聚焦模块：fact ingestion/lifecycle、Trial projection、
Post-process Execution。Trial projection 在一个事务中完成 summary/quality recomputation、metric-point
persistence、diagnostics 与 Trial completed transition。只将 workload-window 的 `fetchall()` 改为
一次遍历、O(1) Python 辅助内存的 cursor accumulator；其余查询和所有持久化语义保持不变。

Trial phase execution 每个 Trial 只调用一次，内部执行 typed request-warmup、first-turn-warmup 与
measured phase intents。它拥有 feed lifecycle、publisher、policy trace、隔离的 warmup state、engine invocation、
persistence start/close/finalize、cleanup 与 failure precedence。Persistence failure 优先；不存在
persistence failure 时保留最早 execution failure；cleanup failure 只成为 diagnostics。Run-scoped
dependencies 在构造时注入，每次执行输入保持小而不可变。

## User Stories

1. 作为压测操作者，我希望重构后五种 workload mode 的运行结果保持不变，以便既有性能基线仍可比较。
2. 作为压测操作者，我希望相同输入、配置、seed 与依赖继续产生可复现的 Trial，以便回归分析可信。
3. 作为压测操作者，我希望 warmup、steady 与 drain 的语义不变，以便现有测试方法无需调整。
4. 作为压测操作者，我希望 sweep 的 Trial 顺序、guard 与 capacity 判断不变，以便容量结论保持一致。
5. 作为压测操作者，我希望 remote sync 与 export 行为不变，以便现有结果交付流程不受影响。
6. 作为配置使用者，我希望 CLI、TOML、Docker 与 Helm 的配置字段和默认值不变，以便部署不需要迁移。
7. 作为结果消费者，我希望 SQLite schema 完全不变，以便现有数据库读取工具继续工作。
8. 作为指标消费者，我希望 `FORMULA_VERSION` 和所有指标公式不变，以便历史报告仍可比较。
9. 作为报告消费者，我希望报告列、质量判断和 metric points 不变，以便展示语义保持稳定。
10. 作为领域分析者，我希望 Logical Request、Attempt、Permit、Session 与 Post-process Execution 的含义不变，以便事实模型不漂移。
11. 作为维护者，我希望 `LoadEngine.run_trial(...)` 继续是 Trial 调度的最高执行 seam，以便调用方不需要了解 runtime internals。
12. 作为维护者，我希望 Trial runtime 统一拥有所有 runtime collections，以便状态不再被主循环和失败路径共同操作。
13. 作为维护者，我希望 Independent 与 Session runtime 是同一深模块内的私有变体，以便共享约束而不混淆领域语义。
14. 作为维护者，我希望 runtime state transitions 在一处验证，以便非法生命周期不能从旁路产生。
15. 作为维护者，我希望 count 与 MB 上限在一处执行，以便所有 workload mode 具有相同 hard-bound 语义。
16. 作为维护者，我希望 runtime 统一记录 high-water values，以便内存证据不依赖外部集合检查。
17. 作为维护者，我希望 Attempt、timer、ready、deferred 与 Session references 在一处记账，以便资源不会重复保留。
18. 作为维护者，我希望 terminal fact 发布后相关 runtime references 被及时释放，以便历史处理量不增加常驻内存。
19. 作为维护者，我希望 cancellation、drain timeout 与 invariant failure 共享统一 cleanup，以便所有退出路径释放相同资源。
20. 作为维护者，我希望 runtime 返回 immutable final snapshot，以便 diagnostics 与 summary 不泄漏可变集合。
21. 作为调度策略作者，我希望 policy 的 snapshot/command interface 不变，以便现有策略无需迁移。
22. 作为调度策略作者，我希望 policy 继续不能接管 clock、runtime state、drain 或 cancellation，以便 ADR-0002 的边界保持成立。
23. 作为调度策略作者，我希望 deterministic tick order 不变，以便 same-tick collision 的结果保持稳定。
24. 作为测试作者，我希望 runtime 测试断言行为、snapshot 与 bounds，而不检查具体 collection 类型，以便内部结构可以继续演进。
25. 作为维护者，我希望 `resolve_trial_input(...)` 继续是 scheduling composition 的主要 seam，以便 application 调用保持稳定。
26. 作为维护者，我希望每种 workload mode 只有一个 typed adapter，以便 mode-specific mapping 不再散落。
27. 作为维护者，我希望 typed adapter 只负责该 mode 的字段映射，以便 registry、identity 和 validation 不被复制。
28. 作为维护者，我希望 scheduling resolution 统一查找冻结 registry bindings，以便运行实现与 manifest 一致。
29. 作为维护者，我希望 scheduling resolution 统一验证 binding compatibility，以便错误在 Trial 开始前同步失败。
30. 作为维护者，我希望 binding order 在一处确定，以便 policy hash 与执行顺序不会漂移。
31. 作为复现分析者，我希望 normalized policy identity 完全不变，以便已有 `scheduling_policy_hash` 仍可比较。
32. 作为复现分析者，我希望 policy manifest inputs 完全不变，以便 Trial provenance 不受内部模块拆分影响。
33. 作为维护者，我希望 limits 与 mode mapping 同步解析，以便 TrialInput 不会拼接互相矛盾的值。
34. 作为维护者，我希望 built-in modes 与测试原子迁移到 typed adapters，以便不存在双实现时期的歧义。
35. 作为维护者，我希望删除 `PolicyParts` 兼容路径，以便宽松 object seam 不成为永久架构。
36. 作为测试作者，我希望 composition 测试以 resolved TrialInput 和 manifest 为断言对象，以便测试不绑定中间 mapping 形状。
37. 作为数据管线维护者，我希望 runtime feed 从冻结的 Selection 开始，以便执行数据与已记录选择完全一致。
38. 作为数据管线维护者，我希望 feed 只接收 frozen feed plan，以便 runtime 不重新解释 raw workload config。
39. 作为压测操作者，我希望 rank window 与 cycle 语义不变，以便相同 Selection 产生相同供给顺序。
40. 作为维护者，我希望 feed 同时执行 count 和 MB bounds，以便大数据供给始终有界。
41. 作为维护者，我希望 SQLite 读取保持 read-only，以便 Trial 不能修改 prepared dataset。
42. 作为维护者，我希望 SQLite 阻塞读取位于明确线程边界，以便 event loop 不被数据访问阻塞。
43. 作为维护者，我希望 engine 只依赖 async feed interface，以便同步 fallback 不会潜入 runtime 路径。
44. 作为维护者，我希望 application 不再持有 raw cursor，以便 close lifecycle 只有一个所有者。
45. 作为维护者，我希望 feed close 可重复且在失败路径执行，以便 SQLite resources 总能释放。
46. 作为诊断消费者，我希望 feed 提供 immutable diagnostics snapshot，以便报告可读取状态而不能修改 runtime。
47. 作为测试作者，我希望同一 feed contract 可由 SQLite adapter 与 in-memory adapter 验证，以便测试快速且生产行为有真实证据。
48. 作为维护者，我希望 LoadEngine 只保留轻量 defensive bounds invariant，以便防御错误 adapter 而不复制正常职责。
49. 作为结果维护者，我希望 schema 与 connection policy 只有一个 canonical authority，以便内部拆分不产生多个数据库规则来源。
50. 作为结果维护者，我希望事实 ingestion 与 Trial projection 分离，以便 event 写入和派生计算拥有不同清晰职责。
51. 作为结果维护者，我希望 Post-process Execution 生命周期有聚焦模块，以便 export 与 remote sync 不依赖整个 store facade。
52. 作为结果维护者，我希望宽 `SqliteResultStore` facade 在原子迁移后删除，以便调用方只看到所需能力。
53. 作为结果消费者，我希望 Trial projection 从持久化事实重新计算 summary，以便事实仍是权威来源。
54. 作为结果消费者，我希望 Trial projection 在同一事务中持久化 metric points 与质量结果，以便不存在部分完成状态。
55. 作为结果消费者，我希望 Trial 只在 projection 全部成功后标记 completed，以便 completed 始终表示结果完整。
56. 作为诊断消费者，我希望 Trial diagnostics 与 projection 一起提交，以便完成状态和诊断属于同一事实边界。
57. 作为维护者，我希望 projection failure 保留明确失败状态，以便事务错误不会被误报为成功。
58. 作为性能工程师，我希望 workload-window 聚合不物化全部成功请求，以便大 Trial 的 projection 内存保持 O(1)。
59. 作为性能工程师，我希望 cursor accumulator 一次顺序消费 workload rows，以便结果与 ORDER BY 语义一致且内存不随样本增长。
60. 作为测试作者，我希望通过临时 SQLite 写入事实并验证 exact projection，以便测试覆盖真实 schema 与事务。
61. 作为 application 维护者，我希望每个 Trial 只调用一次 phase execution module，以便 phase lifecycle 不再分散。
62. 作为 application 维护者，我希望 request warmup、first-turn warmup 和 measured execution 使用 typed phase intents，以便差异显式且接口收窄。
63. 作为 application 维护者，我希望 phase module 统一创建并关闭 workload feed，以便 warmup 与 measured 不重复资源管理。
64. 作为 application 维护者，我希望 phase module 统一创建 publisher 与 policy trace，以便 manifest 记录顺序一致。
65. 作为 application 维护者，我希望 phase module 统一调用 engine，以便三条路径共享相同执行骨架。
66. 作为 application 维护者，我希望 phase module 统一管理隔离的 first-turn warmup state，以便 measured context 不受隐式跨 cohort 状态影响。
67. 作为 application 维护者，我希望 phase module 统一执行 persistence start、close 与 finalize，以便调用方不需记忆顺序。
68. 作为 application 维护者，我希望 run-scoped dependencies 在构造时注入，以便每次 phase invocation 输入保持小而稳定。
69. 作为 application 维护者，我希望 phase result 只返回外部需要的事实和摘要，以便内部资源不穿透 seam。
70. 作为故障分析者，我希望 persistence failure 优先报告，以便事实完整性问题不会被次要异常遮蔽。
71. 作为故障分析者，我希望没有 persistence failure 时保留最早 execution failure，以便根因顺序可预测。
72. 作为故障分析者，我希望 cleanup failure 作为 diagnostics 保留而不替换主失败，以便既不丢证据也不误判根因。
73. 作为测试作者，我希望通过 in-memory protocol adapter 和临时 SQLite 测试 phase execution，以便不依赖私有 monkeypatch seam。
74. 作为测试作者，我希望删除只验证 orchestration 调用细节的测试，以便重构不被旧函数分解锁定。
75. 作为 release engineer，我希望每个 deepening step 都有独立 tracer-bullet 验收，以便依赖可控且问题可定位。
76. 作为 release engineer，我希望 production AST 不增长，以便架构深化通过隐藏复杂性而不是增加层数完成。
77. 作为 release engineer，我希望完整非 E2E suite、Ruff、compileall、lock check 与 diff check 通过，以便行为等价有自动化证据。
78. 作为安全审查者，我希望 diagnostics 和失败信息继续不包含 prompt、response 或 secret，以便重构不扩大敏感信息暴露面。
79. 作为架构维护者，我希望不新增“Trial Runtime”领域词汇，以便实现术语不会污染 ubiquitous language。
80. 作为未来维护者，我希望删除任一 deep module 会明显迫使其复杂性重新散回调用方，以便模块确实具有 depth。

## Implementation Decisions

- 本工作是保守范围、严格 behavior-equivalent 的内部重构。不得改变外部配置、默认值、CLI、
  schema、指标、公式、报告、prepared dataset、Selection、manifest、remote sync 或 workload semantics。
- 实施顺序固定为：Trial runtime ownership；scheduling resolution；Prepared workload feed；
  persisted-fact projection；Trial phase execution。Blocking edges 必须表达为 `1 → 2 → 4 → 5 → 3`。
- 第一阶段建立一个深 Trial runtime module，内部使用 Independent 与 Session 两个私有 typed state
  variants。它拥有 runtime collections、所有合法 state transitions、不变式、count/MB bounds、
  reference accounting、high-water accounting、cleanup 和 immutable final snapshot。
- `LoadEngine` 保留 clock、deterministic tick order、policy calls、event publication、duration boundary、
  drain 和 cancellation。公开的 `run_trial(...)` contract、snapshot/command semantics 和 scheduling
  contract version 均不改变。
- Runtime module 不暴露具体 dict、set、heap、queue、task collection 或 cursor position。LoadEngine
  通过意图方法和 immutable views 与其交互，不再任意读写内部容器。
- 第二阶段建立一个深 scheduling resolution module，并保留 `resolve_trial_input(...)` 作为真实外部
  seam。该模块输出与当前完全相同语义的 frozen Trial input、resolved policy、limits、identity 与
  manifest inputs。
- 五种 built-in workload mode 各有一个 typed mode adapter。Adapter 只将该 mode 的 typed config
  映射为 resolution input；registry lookup、binding compatibility、binding order、normalization、
  identity、limits 和 policy construction 由深 resolution module 统一处理。
- 所有 built-in modes 与测试原子迁移。不保留永久 `PolicyParts` compatibility path，不允许生产代码
  同时支持旧宽 object seam 与新 typed seam。
- Runtime policy interface 不在本规格中重新设计。若实施发现必须改变 snapshot/command contract、
  policy hash 或 scheduling contract version，则停止该 ticket 并回到规格决策，不得顺手扩大范围。
- 第三实施阶段建立 Prepared workload feed。Feed 从 frozen Selection 与 frozen feed plan 构造，拥有
  rank window、cycle、count/MB bounds、SQLite read-only cursor、async thread isolation、diagnostics
  snapshot 和 close lifecycle。
- Feed 对 LoadEngine 只提供 async interface，包括有界获取 workload units、按需获取 Session Turn、
  exhaustion observation、immutable diagnostics 与 close。不得提供 runtime 使用的同步 fallback。
- 生产 adapter 使用 prepared SQLite；测试 adapter 使用 in-memory facts。两者实现同一行为 contract。
  Application 不再持有 raw cursor，LoadEngine 只验证 adapter 未突破已声明的防御性边界。
- Feed plan 由 composition 冻结，包含 Selection rank window、cycle 与执行需要的 bounds；feed 不读取或
  重新解释 raw workload configuration。Prepared 与 Selection schemas、cache identity 和顺序语义不变。
- 第四实施阶段保留一个 canonical SQLite schema/connection authority，并拆出 focused fact
  ingestion/lifecycle、Trial projection 与 Post-process Execution modules。迁移完成后删除永久宽
  `SqliteResultStore` facade；不得保留仅转发全部旧方法的兼容层。
- Fact ingestion/lifecycle 负责 Run/Trial lifecycle 与 typed event facts 的有界、异步写入。Post-process
  Execution module 负责 export/remote-sync execution 的 append-only lifecycle。二者不负责 Trial
  summary projection。
- Trial projection 在一个数据库事务中读取 persisted facts，重新计算 summary、quality 与 metric
  points，持久化 diagnostics，并最后将 Trial 标记 completed。任一步失败时不得提交部分 projection。
- SQLite schema、table/column semantics、`FORMULA_VERSION`、quality criteria、metric definitions、
  report queries 与 Post-process Execution facts 严格保持不变。
- 只优化 workload-window projection 的全量 Python materialization：以 ordered SQLite cursor 做
  single-pass accumulator，Python 辅助内存为 O(1)。不得借本规格重写所有 SQL 或改变窗口算法。
- 最后建立一个 deep Trial phase execution module，每个 Trial 从 application orchestration 只调用一次。
  它内部接受 typed request-warmup、first-turn-warmup 和 measured phase intents，并保持现有执行顺序。
- Phase execution module 拥有 feed、publisher、policy trace、隔离的 warmup state、engine invocation、persistence
  start/close/finalize、cleanup 与 result assembly。调用方不再传递 persistence callback 或分别管理三条
  phase lifecycle。
- Run-scoped dependencies 在 phase executor construction 时注入；per-execution input 只携带 Trial、
  phase intent、frozen plans 与必要 criteria。不得重新引入 7–9 个松散参数的宽函数 seam。
- Failure precedence 固定：persistence failure 为 primary；否则保留 earliest execution failure；cleanup
  failure 记录为 diagnostics，不覆盖 primary failure。所有失败路径仍完成可安全执行的 cleanup。
- Warmup exclusion from measured facts、first-turn context seeding、sweep guard/capacity、remote sync、
  run completion 和 failure status semantics 不变。
- 不在 `CONTEXT.md` 增加 “Trial Runtime”。它是 implementation architecture term，不是新的领域对象。
- 每个 ticket 都应删除或收窄相应旧路径；不得以新增 wrapper、manager、facade 和 adapter 的堆叠来
  声称模块深化。最终 production AST node count 不得高于本规格开始时的基线。

## Testing Decisions

- 好测试只验证外部行为、持久化事实、immutable snapshots、bounds 和 failure semantics，不读取私有
  collection，不断言 helper 调用次数，也不依赖文件拆分或具体 class layout。
- Trial runtime 的最高 seam 继续是 `LoadEngine.run_trial(...)`。保留现有五种 workload mode、same-tick
  collision、duration、drain、cancellation、retry、Session lifecycle、oversize 与 cleanup contract tests。
- Runtime 另增加少量 compact internal-seam tests，验证 Independent/Session transition legality、reference
  release、count/MB high-water 与 final snapshot；这些测试只能使用公开于 module 内部 seam 的 typed
  operations，不能检查具体 dict/set/heap/task containers。
- Scheduling resolution 的主要测试 seam 是 `resolve_trial_input(...)`。测试覆盖五种 typed mode adapter、
  binding order、compatibility failure、limits、policy isolation、normalized identity、policy hash 与 manifest
  equivalence。现有 composition tests 是 prior art，但迁移后应显著收缩。
- Prepared workload feed 通过同一 async contract 分别测试 production SQLite adapter 与 in-memory adapter。
  场景覆盖 frozen Selection rank window、cycle、count/MB bounds、oversize、Session Turn lookup、exhaustion、
  async thread isolation、immutable diagnostics、idempotent close 与失败 cleanup。
- Feed memory tests 使用递增 prepared dataset，断言高水位由配置限制而不是总数据量决定。测试不得使用
  `list(...)`、整表 DataFrame 或其他全量物化来构造运行期断言。
- Persisted-fact modules 使用 temporary SQLite，先通过 fact ingestion 写入真实 Logical Request、Attempt、
  Session、Permit 和 diagnostics facts，再调用 Trial projection，验证 exact summary、quality、metric
  points、formula version、Trial status 与 transaction rollback。
- Workload-window projection 测试使用递增事实量与受控 completion timestamps，断言结果与当前算法精确
  等价，并证明 Python 辅助内存不随成功请求数线性增长。现有 result-store tests 是 prior art。
- Post-process Execution tests 继续验证 export 与 remote-sync invocation 的 append-only identity、terminal
  status、failure/retry 和 artifact/delivery facts，但通过聚焦 module seam 而不是宽 store facade。
- Trial phase execution 使用 temporary SQLite 与 in-memory protocol adapter 做 integration tests。覆盖无
  warmup、request warmup、first-turn warmup、measured success、engine failure、publisher failure、persistence
  failure、cleanup failure、cancellation 与 failure precedence。
- Phase tests 断言 persisted facts、policy trace、warmup/measured cohort isolation、Trial result/status 和 diagnostics，删除
  仅 monkeypatch 私有 orchestration helper 或断言具体调用顺序的旧测试。
- Application-level tests 只保留少量完整 Trial scenarios，证明调用方对每个 Trial 只进入一次 phase
  execution seam，并证明 warmup、sweep、remote sync 与 Run lifecycle 的外部语义未变。
- 每个 tracer-bullet ticket 采用小步 red-green-refactor：先在约定 seam 添加行为测试，再迁移一个完整
  vertical slice，最后删除被替代路径。任何 ticket 不得依靠暂时的双实现长期保持绿色。
- 每个 ticket 至少运行 focused pytest、Ruff、compileall 与 `git diff --check`。最终验收运行
  `uv lock --check`、完整非 E2E pytest、Ruff、compileall、production AST/code-size gate 与 diff check。
- Docker、网络、真实模型和 MySQL E2E 默认不运行，因为本规格不改变这些外部契约；若实施需要运行，
  必须按项目边界另行获得用户明确授权。
- 完成所有 tickets 后执行一次 Standards/Spec 双轴 code review，规格轴以本文为准，重点检查行为等价、
  dependency order、模块 depth、bounded memory、事实完整性与旧 facade 删除情况。

## Out of Scope

- 修改 SQLite schema、迁移策略、table/column semantics 或 result database compatibility policy。
- 修改 `FORMULA_VERSION`、metric formulas、quality criteria、headline metrics、报告列或展示语义。
- 修改 prepared dataset 或 Selection schema、cache key、rank/cycle semantics、tokenizer fingerprint 或数据准备流程。
- 修改 workload mode 配置、默认值、arrival/admission/ready-selection/think-time/context/error semantics。
- 修改 scheduling snapshot/command contract、deterministic tick order、policy hash、manifest fields 或 contract version。
- 新增 workload mode、plugin category、protocol、dataset reader、adapter、recipe、reporter 或 result sink。
- 修改 CLI、TOML、Docker、Helm、发布制品布局、依赖或锁文件。
- 修改 HTTP transport、stream parsing、retry、timeout、payload 或 protocol-specific behaviour。
- 修改 warmup、first-turn warmup、sweep、drain、cancellation、export 或 remote-sync 的产品行为。
- 引入 public Trial Runtime 领域实体或修改 `CONTEXT.md` 的 ubiquitous language。
- 保留永久 `PolicyParts`、raw cursor、wide result store 或 orchestration compatibility facades。
- 对所有 result queries 做通用性能重写；本规格只处理已确认的 workload-window Python materialization。
- 使用 Docker、网络、真实模型或 MySQL 作为默认完成条件。
- 提交、push、tag、PR 或修改与本架构重构无关的用户文件。

## Further Notes

- 本规格综合了 2026-07-29 的架构审查与后续逐项确认，采用用户明确选择的保守范围。
- 现有统一 LoadEngine scheduling contract 已完成并通过 `580 passed, 2 skipped` 的非 E2E 基线；该结果是
  后续行为等价验收的起点，而不是修改契约的许可。
- 五个候选的优先级不是文档编号顺序。实施 blocking order 为 `1 → 2 → 4 → 5 → 3`，因为 Trial phase
  execution 必须最后消费已经稳定的 runtime、composition、feed 与 persistence seams。
- 测试 seam 已在规格形成前逐项确认：保留最高现有 seams，仅在 deep module 内增加最少量 typed seam。
- “Trial Runtime” 仅表示内部实现模块。领域语言继续使用 Logical Request、Attempt、Permit、Rejected
  Request、Deferred Request、Expired Request、Unmet Permit、Session 和 Post-process Execution。
- 后续应使用 `/to-tickets` 将本文拆为 tracer-bullet tickets，并显式记录上述 blocking edges；本规格
  本身不授权实施代码。
