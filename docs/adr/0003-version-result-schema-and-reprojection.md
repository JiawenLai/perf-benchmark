# ADR-0003：结果 schema、公式版本与重投影分离演进

- 状态：Accepted
- 日期：2026-08-02

## 背景

canonical SQLite 已保存 request、attempt、session、arrival、Trial policy、measured/steady bounds 和
versioned metric points，但 schema v5、公式升级和投影执行此前没有统一兼容策略。继续把三者
混在一起会导致旧库被猜测式修改，或让调用者在重投影时绕过 Trial 开始时冻结的 policy。

## 决策

1. `perf-benchmark-results-v5` 是当前唯一可写 schema。空路径可创建；结构签名或
   `schema_info` 不匹配的非空库在任何修改前失败。
2. 本版本不做 v3/未知 schema 的原地迁移。未来需要结构迁移时采用 copy-on-write：复制到新库、
   校验各事实表 row count/hash，再原子发布；schema migration 与 metric reprojection 分开执行。
3. 公式升级只新增新的 `formula_version` metric points。旧版本点继续保留，报告默认读取当前
   `FORMULA_VERSION`；`projection_formula_version` 表示该 Trial 最近成功生成的公式版本。
4. `TrialProjection.project(...)` 只接受 `TrialProjectionRequest`。quality/goodput policy 的唯一来源
   是 `trials.projection_policy_json`，调用者不能在投影时临时覆盖。
5. `perf-benchmark reproject --db DB --run-id RUN_ID [--dry-run]` 只处理 canonical v5、
   projection contract v2 且已有有效 `measured_start_ns/measured_end_ns` 的 completed Trial。它从持久化事实重新计算
   当前公式版本，每个 Trial 独立事务提交；不修改 logical request、attempt、session 或 arrival 事实，
   不覆盖旧公式点，也不改变原完成时间。
6. dry-run 只列出 Trial、原公式版本、目标公式版本和 measured duration，不写数据库。
7. formula v2 不再从普通流式 event/chunk 数推断 speculative acceptance。没有服务端
   accepted/rejected/draft counter 事实时，这两个字段为 unavailable (`None`)。
8. formula v3 增加逐请求 decode throughput 的 token 加权平均，以及 cache usage 的
   可观测请求数、请求命中率和 token 命中率；usage 缺失不计作 cache miss。
9. schema v5 在 Trial 保存权威 measured start/end，并让 `metric_points.value` 可空，同时保存
   availability、unavailable reason 与 valid/expected/missing sample counts。formula v5 与
   `repetition-v2` 使用这些事实生成可审计的 Sweep Point robust evidence。

## 结果

- 相同 facts、冻结 policy、duration、代码和依赖可重复得到当前版本 metric points。
- 不同 formula version 的指标可以在同一库并存，历史口径不会被静默覆盖。
- 未知 schema 仍不能直接重投影；必须先经过未来设计的 copy-on-write migration 或只读 adapter。
- `reproject` 当前不允许选择任意公式实现；命令始终使用随本版本发布并测试过的公式版本。
