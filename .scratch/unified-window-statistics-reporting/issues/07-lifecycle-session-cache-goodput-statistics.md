# 07 — Lifecycle, Session, Cache and Goodput Statistics

**What to build:** 让用户在统一矩阵中查看负载是如何被接收、执行、重试、完成、缓存命中并通过 goodput 条件的。

**Blocked by:** 04 — Steady and Steady-Core Windows

**Status:** resolved

- [x] Logical Request 指标覆盖 offered、admitted、succeeded、failed、rejected、expired 和 success rate，互斥终态不因 retry 重复计数。
- [x] Attempt 指标覆盖 attempts 和 retries，并与 Logical Request headline counts 保持不同粒度。
- [x] Session 指标覆盖 started/completed/failed、success rate、duration、completed/expected turns 和 incomplete Session。
- [x] cache 指标区分正命中、显式零 miss 和 usage 不可观测，并分别报告 observation、request hit 和 token hit rate。
- [x] goodput 报告 qualified requests、rate 和 percentage，并使用当前窗口的可用指标事实。
- [x] 所有指标持久化单位、availability 和窗口身份，并在统一报表中不重复打印。

## Answer

Formula v6 的五窗口矩阵现在以 Logical Request 终态事实统计
offered/admitted/succeeded/failed/rejected/expired 和 success rate，Attempt 的
attempts/retries 保持独立粒度。Goodput 通过 terminal attempt 连接每请求指标
事实，按当前窗口报告 qualified requests、req/s 和成功请求占比，
retry 不会放大 headline 或 goodput。

Session 窗口 cohort 现同时保留 started/completed/failed、success rate、duration、
completed/expected turns 与 incomplete Session，包括已开始但未终止的 Session。
Cache 统计仅以 terminal successful Logical Request 为分母：正 cached token 为 hit，
cached_tokens=0 为可观测 miss，NULL 为 usage 不可观测；token hit rate 只使用
可观测 prompt token 分母。无可观测 cache usage 时保存 NULL +
`cache_usage_unobservable`，不伪造零命中率。

新增高层回归验证 retry 粒度、tail 窗口 goodput、未完成 Session、轮次总数、
cache hit/miss/unobservable 三态、metric point 单位/availability 以及 HTML 单行展示。
聚焦验证覆盖新测试、Result Store、Trial Projection、Console/HTML、重复聚合、
Result Projection 和 Unified Load Engine 相关用例；Ruff、results `compileall` 与
`git diff --check` 通过。
