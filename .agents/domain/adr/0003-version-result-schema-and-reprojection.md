# ADR-0003：结果 schema、公式版本与重投影分离演进

- 状态：Accepted
- 日期：2026-08-26
- 修订：writable schema 对齐实现 `perf-benchmark-results-v12`（原 v7 表述废止）

## 背景

canonical SQLite 已保存 request、attempt、session、arrival、Trial policy、measured/steady bounds 和
versioned metric points，但 schema、公式升级和投影执行此前没有统一兼容策略。继续把三者
混在一起会导致旧库被猜测式修改，或让调用者在重投影时绕过 Trial 开始时冻结的 policy。

## 决策

1. `perf-benchmark-results-v12` 是当前唯一可写 schema。空路径可创建；结构签名或
   `schema_info` 不匹配的非空库在任何修改前失败。历史 v6/v7 等库不迁移，必须重新生成。
2. 不提供历史 schema migration、adapter 或 fallback。非当前 schema 的结果库必须重新生成。
3. 公式升级替换该 Trial 的旧统计点；`projection_formula_version` 表示最近成功生成的公式版本，
   报告不得混读多个公式版本。
4. `TrialProjection.project(...)` 只接受 `TrialProjectionRequest`。quality/goodput policy 的唯一来源
   是 `trials.projection_policy_json`，调用者不能在投影时临时覆盖。
5. `TrialProjection.project(...)` 只处理当前可写 schema（v12）、projection contract v2 且已有有效
   `measured_start_ns/measured_end_ns` 的 completed Trial。它从持久化事实生成当前公式版本，
   每个 Trial 在独立事务中提交；不修改 logical request、attempt、session 或 arrival 事实，
   不改变原完成时间。
6. 本版本不提供历史结果重投影 CLI；公式升级若需要处理历史库，必须另行设计受控维护流程。
7. formula v2 不再从普通流式 event/chunk 数推断 speculative acceptance。没有服务端
   accepted/rejected/draft counter 事实时，这两个字段为 unavailable (`None`)。
8. formula v3 增加逐请求 decode throughput 的 token 加权平均，以及 cache usage 的
   可观测请求数、请求命中率和 token 命中率；usage 缺失不计作 cache miss。
9. schema 含 `trial_windows`，保存五个窗口的边界、时长和 availability。formula v6 使用
   NumPy 的离散百分位、样本标准差和规范统计名生成完整窗口矩阵；`repetition-v2` 继续生成可审计的
   Sweep Point robust evidence。
10. Console、Trial HTML、Comparison HTML、CSV 和 XLSX 只读取当前 formula-v6 Trial points 与
    repetition-v2 Point Summary。Comparison 不提供 metric/statistic selector，首个 Run 固定为 baseline。

## 结果

- 相同 facts、冻结 policy、duration、代码和依赖可重复得到当前版本 metric points。
- 一个 Trial 只暴露当前公式统计，不会混入历史口径。
- 未知 schema 不能直接重投影，必须重新生成结果库。
