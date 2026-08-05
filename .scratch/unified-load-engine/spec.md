# Unified LoadEngine Scheduling Specification

Status: resolved

## Problem Statement

作为压测工具使用者和维护者，我希望五种 workload mode 具有一套一致、可解释且可复现的
Trial 调度语义。目前独立请求模式通过 `decide` 驱动 `LoadEngine` 内的一条循环，而 Session
模式通过 `drive` 进入另一条 Session runner 循环。相同的容量、arrival、duration、drain、
Attempt completion 和事件发布问题因此被分散处理，调用方还需要知道 controller 属于哪一种
调度接口。

这种分裂让 Session 看起来像另一套执行系统，使 fixed concurrency、request rate、historical
replay、fixed active Sessions 和 Session request rate 难以共享确定性顺序、有界状态、生命周期
校验和验收测试。Session rate 的独立循环还直接管理 queue、heap、task 和 timer，增加了在不同
路径产生细微语义差异的风险。当前面向用户的部分内存配置和 diagnostics 使用 bytes，也不符合
已经确认的统一 MB 口径。

用户需要的是一个 Trial 级调度模块：所有模式经过同一个公开入口和唯一 async loop；策略只
表达领域意图；`LoadEngine` 统一拥有时间、状态、Attempt、事件顺序、duration 和 drain。该重构
必须保持领域事实和指标语义完整，同时使内存上界能够由配置证明，而不是依赖具体路径的实现
习惯。

## Solution

深化现有 `LoadEngine`，将它作为五种 workload mode 的唯一 Trial 执行模块。Application 在
Trial 开始前冻结 plugin registry，将 raw workload 配置解析为 Trial 专属的
`ResolvedSchedulingPolicy`，并构造一个 immutable `TrialInput`。调用方只使用
`LoadEngine.run_trial(...)`，不再传入具有 `decide` 或 `drive` 双重语义的 controller。

`LoadEngine` 运行一个确定性的 async loop。每个 tick 只读取一次 monotonic clock，按 dispatch
sequence 处理完成的 Attempt，按稳定顺序激活 timer，在 count/MB 上限内填充 input buffer，
然后向同步 policy 提供 bounded immutable snapshot。Policy 返回一个封闭的 typed command，
engine 校验 generation、eligibility、cause 和容量后应用它，并统一发布领域事件。queue、heap、
task、timer、cursor、ID 分配、drain、cancel 和 counter 都隐藏在模块内部。

独立请求仍然不是 Session。Session 继续表示 Trial 内一次有状态的 prepared conversation 执行，
包含一个或多个顺序 Turn，并保持上下文连续性。内部可以共享有界的 1..N-step runtime 表示，
但不会创建新的持久化 Workload Execution 实体，也不会把独立请求伪装成一 Turn Session。

重构采用 expand–contract：先增加统一入口和策略 seam，再逐种模式迁移，最后删除旧 `decide`
loop、`drive` 路径、Session rate runner 和临时 adapter。验收以领域事实语义等价加新的确定性
事件顺序契约为准，不要求逐事件复刻旧 scheduler trace。

## User Stories

1. 作为压测操作者，我希望五种 workload mode 通过同一个 Trial 执行入口运行，以便不同模式具有一致的生命周期语义。
2. 作为压测操作者，我希望 fixed concurrency 保持既有并发含义，以便重构不会改变闭环压测结果。
3. 作为压测操作者，我希望 request rate 保持一个全局 arrival stream，以便目标 RPS 不会因 worker 数量而倍增。
4. 作为压测操作者，我希望 historical replay 使用原始相对时间和 time scale，以便回放不会因累计 sleep 漂移。
5. 作为压测操作者，我希望 fixed active Sessions 保持活跃 Session 数量和 Session 内 Turn 串行性，以便模拟真实对话压力。
6. 作为压测操作者，我希望 Session request rate 只有一个全局 Permit stream，以便 Session Turn 的发送速率可追溯。
7. 作为维护者，我希望 application 不需要判断 controller 使用 `decide` 还是 `drive`，以便调用接口保持简单。
8. 作为维护者，我希望 `LoadEngine` 是唯一拥有 async loop 的模块，以便时间和副作用顺序集中在一个地方。
9. 作为维护者，我希望不引入平行的 WorkloadScheduler 中间模块，以便调度复杂度不会被转发层重新暴露。
10. 作为领域建模者，我希望独立请求继续与 Session 区分，以便领域事实不因内部复用而失真。
11. 作为领域建模者，我希望 Session 明确包含一个或多个有序 Turn，以便上下文连续性具有单一含义。
12. 作为指标消费者，我希望一个 retry 继续复用 Logical Request ID 并创建新的 Attempt ID，以便逻辑需求和物理执行分别统计。
13. 作为指标消费者，我希望 Permit 只表示 open-loop Logical Request 机会，以便容量、Session 到达和 think-time 不会污染 Permit 指标。
14. 作为指标消费者，我希望 Unmet Permit、Rejected Request、Deferred Request 和 Expired Request 保持不同事实，以便需求损失原因可审计。
15. 作为结果消费者，我希望 headline totals、throughput 和 goodput 继续以 Logical Request 为口径，以便 retry 不会膨胀业务指标。
16. 作为结果消费者，我希望每个 Attempt 仍有独立可追溯事实，以便实际 HTTP 执行数量可审计。
17. 作为 workload policy 作者，我希望收到 immutable snapshot，以便策略不能直接修改 scheduler state。
18. 作为 workload policy 作者，我希望 snapshot 只包含 bounded candidate view 和稳定引用，以便策略接口不会泄漏 prompt、response 或 runtime 对象。
19. 作为 workload policy 作者，我希望 candidate reference 带 generation，以便陈旧引用能够被明确识别。
20. 作为 workload policy 作者，我希望同步返回一个 typed command，以便策略不拥有 I/O、sleep 或事件发布。
21. 作为 workload policy 作者，我希望相同 seed、配置和 snapshot 序列产生相同 command 序列，以便调度决策可复现。
22. 作为 plugin 作者，我希望 command 集合是封闭类型，以便 engine 能完整验证所有可能的意图。
23. 作为 plugin 作者，我希望可以改变 arrival、admission、ready selection、think-time、context 和 error 行为，以便扩展策略而不接管 runtime。
24. 作为 plugin 作者，我希望不能注册任意 command、callback 或副作用，以便 plugin 缺陷不会绕过生命周期约束。
25. 作为维护者，我希望 `WAIT` 和 `STOP` 不属于 policy command，以便等待和终止仍由唯一 async loop 推导。
26. 作为维护者，我希望 policy 只在存在必须解决的 completion、admission 或 ready-selection 决策时被调用，以便策略不能无故停滞 Trial。
27. 作为维护者，我希望同一 tick 的 Attempt completion 按 dispatch sequence 处理，以便并发完成仍产生稳定顺序。
28. 作为维护者，我希望 completion 在新 admission 或 dispatch 之前强制处理，以便 Session 状态不会被后来工作超越。
29. 作为维护者，我希望 timer 按 `(due_ns, stable_sequence)` 激活，以便相同 due time 的行为可重现。
30. 作为维护者，我希望 input buffer 在 completion 和 timer 处理后填充，以便 tick 顺序具有明确契约。
31. 作为维护者，我希望每个 tick 只读取一次 monotonic clock，以便一次决策不会看到互相矛盾的时间。
32. 作为压测操作者，我希望 deterministic、Poisson、Gamma 和 historical arrival 继续使用绝对 due time，以便 scheduler lag 不累计成漂移。
33. 作为压测操作者，我希望到期 Permit 无法使用时立即成为 Unmet Permit，以便系统不会积累 debt 并在之后突发补发。
34. 作为 Session 压测操作者，我希望同一 Session 同时最多存在一个 in-flight Turn，以便对话顺序不会并发错乱。
35. 作为 Session 压测操作者，我希望 think-time 到期只使 Turn ready，而不会伪造 Permit，以便 arrival 和 readiness 保持正交。
36. 作为 Session 压测操作者，我希望 context policy 可以使用实际输出构造下一 Turn 输入，以便 append-actual-output 语义不变。
37. 作为安全审查者，我希望调度 snapshot 和 command 不包含 prompt 或 response 正文，以便敏感内容不会进入策略 trace 或错误事件。
38. 作为维护者，我希望 context adapter 在 resolved policy module 内保持私有，以便内容构造不会扩大公开调度 seam。
39. 作为压测操作者，我希望 Session error policy 可以 retry Turn、skip Turn、end Session 或 abort Trial，以便失败处理保持明确。
40. 作为压测操作者，我希望 duration boundary 后不再创建任何新 Attempt，以便 drain 的含义始终是等待既有在途工作。
41. 作为压测操作者，我希望 duration 后禁止 retry 和 Session 下一 Turn，以便 Trial 不会在 drain 阶段继续扩张。
42. 作为压测操作者，我希望 Deferred Request 在 Trial boundary 变为 Expired Request，以便非终态需求最终有明确结果。
43. 作为压测操作者，我希望仍有未执行 Turn 的 active Session 以 `duration_exhausted` 失败，以便 Session 完成率可解释。
44. 作为压测操作者，我希望 boundary 前已经 in-flight 的 Attempt 在 drain timeout 内继续执行，以便服务响应不会被 duration 立即截断。
45. 作为压测操作者，我希望 drain timeout 发布 typed terminal fact 并取消剩余 Attempt，以便不完整 Trial 可诊断。
46. 作为压测操作者，我希望外部取消走统一 cancellation path，以便每个在途 Logical Request 只产生一个终态。
47. 作为维护者，我希望 Attempt task 数不超过 `max_in_flight`，以便 Trial 时长增加时 task 内存不增长。
48. 作为维护者，我希望 active Session 数不超过 `max_active_sessions`，以便会话 runtime 内存由配置约束。
49. 作为维护者，我希望 ready、thinking 和 in-flight 集合只保存 active Session 引用，以便 Session 状态不会被复制。
50. 作为维护者，我希望 deferred/pending independent requests 与 input buffer 共享 unit 上限，以便 admission 延迟不会形成无界积压。
51. 作为维护者，我希望 input buffer 同时受 unit 和 MB 上限约束，以便大输入不会突破数据面预算。
52. 作为维护者，我希望完成的 Attempt 和终止的 Session 在事实发布后立即释放 runtime 状态，以便历史数量不影响常驻内存。
53. 作为压测操作者，我希望单个 prepared unit 超过配置上限时显式失败，以便 hard bound 不存在首条例外。
54. 作为 Session 压测操作者，我希望动态 context 超过冻结上限时显式失败，以便上下文增长不会耗尽进程内存。
55. 作为配置使用者，我希望所有外部内存配置使用 MB，以便无需手工换算 byte 数。
56. 作为配置使用者，我希望项目明确 `1 MB = 1024 × 1024 bytes`，以便不同入口具有相同换算口径。
57. 作为配置使用者，我希望旧的 `_bytes` 配置不再是 canonical interface，以便 CLI、TOML、Docker 和 Helm 说明统一。
58. 作为维护者，我希望内部仍使用整数 bytes 比较，以便浮点舍入不会破坏 hard bound。
59. 作为压测操作者，我希望 oversize 错误显示对象 identity、实际 MB 和配置 MB，以便快速定位问题数据。
60. 作为复现分析者，我希望每个 Trial 记录 scheduling plugin 的 name、version、规范化配置和顺序，以便知道实际策略组合。
61. 作为复现分析者，我希望相同配置、seed 和 plugin version 产生相同 `scheduling_policy_hash`，以便比较不同运行。
62. 作为复现分析者，我希望 scheduler 语义由独立的 `scheduling_contract_version` 标识，以便工具版本变化不掩盖事件契约。
63. 作为 sweep 使用者，我希望不同 Trial 和 warmup 使用独立 policy 实例，以便 RNG 和 arrival state 不串扰。
64. 作为维护者，我希望 plugin registry 在 composition 后冻结，以便 Trial 期间不能动态替换 scheduler 行为。
65. 作为测试作者，我希望通过 `LoadEngine.run_trial(...)` 验证完整行为，以便测试不会锁定 queue、heap 或 task 实现。
66. 作为测试作者，我希望通过 fake clock、ID source、Attempt executor、event sink 和 bounded cursor 控制场景，以便时序测试稳定。
67. 作为测试作者，我希望 policy 通过 immutable snapshot-to-command seam 单独验证，以便决策测试不依赖真实 async runtime。
68. 作为测试作者，我希望五种模式都有 happy path 和 same-tick collision 场景，以便统一循环的模式差异被覆盖。
69. 作为 release engineer，我希望大数据阶梯测试证明 runtime high-water mark 与处理总量无关，以便发布前验证有界内存。
70. 作为 release engineer，我希望迁移过程始终保持可运行和可回退，以便宽重构不会产生长期红色分支。
71. 作为维护者，我希望最后删除旧 `decide`、`drive` 和临时 adapter，以便代码库只保留一个 canonical 调度路径。
72. 作为维护者，我希望没有永久 `controller=` compatibility facade，以便新代码不会继续依赖旧接口。
73. 作为维护者，我希望新的 scheduler invariant failure 不包含正文，以便失败证据可记录且不泄漏用户数据。
74. 作为报告使用者，我希望新旧 scheduler 在领域事实、ID 关系、终态、指标和持久化结果上语义等价，以便重构前后结果可比较。
75. 作为报告使用者，我希望新 scheduler trace 遵循稳定的新顺序而非复刻旧路径差异，以便未来行为具有单一契约。

## Implementation Decisions

- 遵守 ADR-0002：深化现有 `LoadEngine`，不增加平行的 `WorkloadScheduler`。所有 workload
  mode 通过一个 Trial-oriented interface 和一个 async loop 执行。
- 唯一公开执行 interface 是 `LoadEngine.run_trial(...)`。它接收一个 frozen `TrialInput` 并返回
  `TrialSummary`。Attempt executor、event publisher、monotonic clock 和 ID source 是构造依赖。
- `TrialInput` 包含 Run/Trial identity、bounded cursor adapter、`ResolvedSchedulingPolicy`、duration、
  drain timeout，以及已经换算为内部 count/bytes 的运行上限。它是调用参数，不是持久化实体。
- Application composition 负责读取 strict workload config、冻结 plugin registry，并为每个 warmup
  和 Trial 构造新的 `ResolvedSchedulingPolicy`。`LoadEngine` 不接收 raw Pydantic workload config。
- `ResolvedSchedulingPolicy` 聚合 arrival、admission、ready-selection、think-time、context 和 error
  policy。该重构不扩大到 dataset、protocol、result sink 或报告 plugin resolution。
- Policy scheduling seam 是同步的 immutable snapshot-to-one-command interface。它不执行 async
  I/O、sleep、clock read、事件发布或 runtime mutation，但可以推进 seeded RNG 等确定性私有状态。
- Snapshot 只包含有界 immutable candidate view、snapshot cause 和带 generation 的稳定 reference。
  它不暴露 prompt、response、cursor、queue、heap、task、timer handle 或 mutable Session runtime。
- Context adapter 被封装在 resolved policy module 内。`LoadEngine` 应用 dispatch/completion intent 时
  可以让该私有 adapter 构造下一输入或吸收 Attempt 结果，但正文不进入 scheduling snapshot/command。
- Command 是 `LoadEngine` 所有的封闭 typed union，只表达 Session activation、Logical Request
  admit/defer/reject、Turn dispatch，以及 complete/retry/advance/end-session/abort-trial 等 completion
  intent。Command 不携带 callback、任意 executable payload 或 runtime mutable object。
- `WAIT` 和 `STOP` 不属于 command。没有候选但存在 in-flight work 或未来 timer 时，engine 自己等待；
  cursor exhausted 且不存在未来工作时，engine 自己结束；duration 和 abort 使用明确状态或 intent。
- Generation mismatch、ineligible reference、超过 count/MB 上限、与 snapshot cause 不兼容或未知
  command 都是 scheduler invariant violation。Trial 显式失败，发布不含正文的 typed failure fact，
  然后进入统一 cancellation/cleanup path；不得静默忽略、修复或重试 policy。
- 每个 deterministic tick 固定执行：读取一次 monotonic clock；按 dispatch sequence 收集 completion；
  按 `(due_ns, stable_sequence)` 激活 timer；在 unit/MB 上限内填充 input buffer；构造 snapshot；
  获取一个 command；校验、应用并发布事件。
- Unresolved completion 强制优先。多个 completion 按 dispatch sequence 逐个解决；在全部解决前，
  timer 和 input 可以变为 ready，但不能触发新 admission 或 dispatch。
- Arrival due time 使用绝对 monotonic offset，避免累计 sleep 漂移。Open-loop Permit 不能积累 debt；
  到期无法使用时立即发布 Unmet Permit。
- Permit 只属于 open-loop Logical Request opportunity。fixed-concurrency capacity、Session capacity、
  Session arrival 和 think-time timer 都不能创建 Permit fact。
- Runtime 可以内部共享 bounded 1..N-step representation，但不能增加持久化 Workload Execution
  实体，也不能将 Independent Request 作为 Session 持久化或发布 Session facts。
- Session 保持一条 Turn in flight 的不变量。ready、thinking 和 in-flight 是 active Session 的互斥
  调度状态；terminal Session 在发布事实后释放所有 runtime reference。
- Retry 保留 Logical Request ID，创建新的 Attempt ID。Retry completion、Session advance、end 和 abort
  由 policy intent 决定；`LoadEngine` 负责事实、ID、状态转换和事件顺序。
- Duration 在 tick 开始时一旦被观察到，就关闭所有新 Attempt 创建，包括 independent request、
  retry、Session next Turn 和恰好到期的 timer-ready Turn。已完成 Attempt 的真实结果仍要发布。
- Deferred Logical Request 在 Trial boundary 变为 Expired Request。仍有未执行 Turn 的 active Session
  以 `duration_exhausted` 终止。仅 boundary 前已经 in-flight 的 Attempt 进入 drain。
- Drain 在 `drain_timeout_s` 内等待既有 Attempt。超时发布 `TrialDrainTimedOut`，取消剩余 Attempt，
  并使用同一 cleanup path。外部 cancellation 同样不得留下 task 或重复终态。
- Attempt task 数量受 `max_in_flight` 约束，active Session 受 `max_active_sessions` 约束。ready、thinking、
  in-flight 只保存引用，不复制 Session state。
- Independent deferred/pending requests 与 input buffer 共享 unit bound。达到上限时停止 fetch；新的
  open-loop Permit 仍产生，但因无可用 bounded candidate 而成为 Unmet Permit。
- Input buffer 同时受 unit 和 MB hard bound。历史 Permit、Attempt、Session 和结果内容不保存在
  runtime collection 中；事实发布后只保留 aggregate counter。
- 面向用户的内存配置、CLI、schema、示例、Docker/Helm 配置说明、diagnostics、manifest 和错误文本
  统一使用 `_mb`/MB。Canonical 配置不再暴露 `prefetch_bytes` 或 context `max_bytes`。
- MB 定义为 `1024 × 1024 bytes`。Composition 将配置 MB 一次性转换为整数 bytes，所有 runtime
  enforcement 使用整数 bytes。旧 `_bytes` 字段不保留永久 compatibility facade。
- 单个 prepared unit 超过 input bound，或动态 Session context 超过其 frozen bound 时显式失败，
  报告对象 identity、观测 MB 和配置 MB；不允许首条例外、截断、静默跳过或猜测替代值。
- 每个 Trial 使用独立 resolved policy instance。Warmup、正式 Trial 和 sweep Trial 不共享 RNG、
  arrival cursor、admission state 或其他 mutable policy state。Frozen binding/factory 可以复用。
- Trial manifest 记录 scheduling binding 的 category、name、version、normalized config 和 order，
  并产生稳定 `scheduling_policy_hash`。Factory object identity 和 runtime state 不参与 hash。
- Manifest 增加 `scheduling_contract_version`，初始统一调度器契约版本为 `"2"`。Policy config/version
  变化只改变 policy hash；snapshot/command、tick、boundary/drain 或 command union 语义变化才提升
  contract version。
- 不修改 SQLite result schema 或既有指标公式。新增 identity/version 信息进入现有 manifest/diagnostic
  事实结构；若实施中发现必须修改结果 schema 或指标语义，必须停止并重新获得明确确认。
- 迁移采用 expand–contract：增加新 seam；迁移 fixed concurrency；迁移 request rate 与 historical
  replay；迁移 fixed active Sessions；迁移 Session request rate；切换 application 和 warmup；验证；
  删除旧 `drive`、旧 `decide` loop、Session rate runner 和临时 adapter。
- 不保留永久 legacy `controller=` facade。Contract 阶段只有在所有 canonical caller、warmup、测试和
  docs 都切换完成后才能删除旧路径。
- 迁移前后保留 Logical Request、Attempt、Permit、Session、Turn 和 Post-process Execution 的领域
  事实语义、ID 关系、终态、counts、持久化结果、metrics、duration、drain 和 cancellation 行为。
- 不要求 byte-for-byte 或 event-for-event 复刻旧 trace。新实现必须遵循 versioned deterministic
  event-order contract，并为相同受控输入、配置、seed 和 completion observations 产生相同 trace。

## Testing Decisions

- 最高且主要的 contract seam 是 `LoadEngine.run_trial(...)`。测试注入 deterministic clock、ID
  source、Attempt executor、event sink 和 bounded cursor，并只观察 `TrialSummary`、外部 Attempt
  records、published events 和 persisted facts。
- Contract test 不读取 mutable queue、heap、task set、timer handle、cursor position、internal counter
  collection 或 Session runtime。只要外部契约不变，内部状态表示可以重构。
- 第二个且唯一必要的内部 seam 是 immutable snapshot-to-command policy interface。Policy unit test
  验证候选选择、arrival sequence、admission、think-time、error action、seed reproducibility 和 invalid
  input failure，不启动真实 async loop。
- 五种 workload mode 各有完整 happy path：fixed concurrency、request rate、historical replay、fixed
  active Sessions 和 Session request rate。每条场景断言其核心 arrival/capacity/Session 语义和事实。
- 五种 workload mode 各有 same-tick collision test，使 Attempt completion、timer activation 和 input
  availability 同时发生，并断言 completion priority、dispatch-sequence ordering 和 stable timer order。
- 独立请求生命周期场景覆盖 Admit、Defer、Reject、Expired、Unmet Permit、cursor exhaustion、duration、
  cancellation 和 drain timeout。现有 fixed-concurrency 和 arrival controller 测试是 prior art。
- Session 生命周期场景覆盖 Turn seriality、think-time、context policies、ready selection、Session
  replacement、retry/skip/end/abort、duration exhaustion、warmup first-turn state 和 global Permit stream。
  现有 Session engine 和 Session rate 测试是 prior art。
- Retry 测试断言 Logical Request ID 稳定、Attempt ID 更新、headline total 只计一次、Attempt send count
  包含每次执行，并验证 terminal event 只出现一次。
- Duration 测试使用 fake clock 精确覆盖 boundary 前后、timer 恰好到期、Attempt 恰好完成和 retry 候选。
  Boundary 后不得观察到新的 Attempt start。
- Drain 测试覆盖成功 drain、drain timeout、外部 cancellation 和 critical event sink failure；每条路径
  都必须释放 task 并产生明确 Trial/Request 终态。
- Invariant 测试使用故意错误的 policy adapter 返回 stale generation、wrong candidate、over-limit 或
  incompatible command，并断言 typed failure fact、无正文泄漏和统一 cleanup。
- Memory contract test 断言 input/deferred high-water、active Session、ready/thinking refs 和 Attempt task
  不超过配置上限。使用递增 Trial 工作量证明 high-water 与已处理总量无关。
- Oversize 测试覆盖单个 prepared unit 和 append-actual-output context，断言显式 MB 错误且不 dispatch、
  不截断、不跳过。现有 cursor feeder 和 context bound 测试是 prior art。
- 配置测试覆盖 canonical `_mb` 字段、strict rejection of `_bytes` 字段、MB-to-bytes conversion、跨字段
  memory budget validation，以及 CLI/TOML/schema/examples/Docker/Helm 行为一致。
- Manifest 测试断言 scheduling binding identity、normalized config、stable policy hash、Trial instance
  isolation 和 `scheduling_contract_version="2"`。Factory address 和 mutable RNG state 不影响 hash。
- Application integration test 断言 raw config 只在 composition 被解析一次，`LoadEngine` 只收到 frozen
  Trial input/resolved policy，并验证 warmup 与正式 Trial 使用不同 policy instance。
- Expand–contract 的每个迁移阶段保持 focused tests 通过。迁移 ticket 不能通过复制整套 scheduler loop
  获得绿色测试；共享行为必须进入统一 `LoadEngine` implementation。
- 每个实现 ticket 使用 TDD 完成一个可验证 vertical slice。提交前至少运行 `uv lock --check`、Ruff、
  compileall、相关 pytest 和 `git diff --check`；最终 integration ticket 运行完整非 E2E suite。
- Docker、网络和真实模型 E2E 不属于默认验收，因为本次调度重构可以通过 deterministic adapter 证明。
  如果实现阶段需要运行现有 Ollama E2E，必须先获得用户明确授权。
- 最终代码必须执行一次基于本 spec 的 Standards/Spec 双轴 code review，并修复所有 blocking finding。

## Out of Scope

- 把 Independent Request 重定义为一 Turn Session，或为两者新增持久化 Workload Execution 实体。
- 引入平行的 public `WorkloadScheduler`、worker-owned scheduler loop 或永久 controller compatibility facade。
- 允许 plugin 注册任意 scheduler command、async decision hook、runtime callback 或 mutable queue access。
- 扩展 dataset reader/adapter/builder、protocol client、request middleware、result sink、exporter 或报告架构。
- 修改 SQLite result schema、指标公式、headline metric 含义或结果报告列语义。
- 改变 prepared dataset、selection、tokenizer fingerprint 或 dataset cache identity。
- 保存 prompt、response 正文或其他敏感内容到 scheduler snapshot、command、manifest、diagnostic 或错误事件。
- 修改 request payload parsing、protocol-specific streaming semantics 或 HTTP transport timeout 行为。
- 修改 workload mode 的业务默认值、arrival distribution 数学定义、Session ready-selection 权重或 error
  policy 默认动作，除内存配置单位从 bytes 迁移为已确认的 MB canonical interface 外。
- 为旧 `_bytes` 配置保留永久 alias、compat facade 或双重文档口径。
- 在 runtime/Trial 期间动态加载、替换或重新解析 plugin。
- 运行需要 Docker、网络、MySQL 或真实模型下载的 E2E，除非用户在实施阶段另行明确授权。
- 创建 Git commit、tag、push 或 PR；这些操作仍需要用户单独明确授权。

## Further Notes

- 本 spec 实现 ADR-0002，并以《统一 LoadEngine 架构》讨论文档作为详细时序和边界来源。
- 当前代码中的 `LoadEngine.run(...)` 会根据 controller 是否具有 `decide` 在两条路径间路由，Session
  workload 通过独立 runner 管理 active/ready/thinking/task 状态；这些是本次 contract 阶段要删除的
  legacy shapes，不是目标 interface。
- 当前配置仍使用 `prefetch_bytes` 和 context `max_bytes`，部分 manifest/diagnostics 也以 bytes 命名。
  实施必须同步 strict config、schema、CLI/TOML 示例、测试 fixtures、用户文档和发布配置说明。
- `CONTEXT.md` 是领域 glossary，不应加入 snapshot、command、policy、queue 或 timer 等实现术语。
- Parent spec 的 tracker 状态为 `ready-for-agent`，但实施前仍应运行 `$to-tickets`，将 expand–contract
  迁移拆成 blockers-first 的 tracer-bullet tickets；不要直接把整个 spec 交给单个实现上下文。
