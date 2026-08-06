# SQLite 结果库

SQLite 是本地唯一事实库。canonical schema v5 的主要表包括 runs/trials、
logical_requests、request_results、arrival_facts、session_results、metric_points、
result_outbox、post_process_executions 和 schema_info。当前实现只支持从空路径创建结果库；
`schema_info` 保存唯一的 schema identity。再次打开同一 canonical 结果库是幂等操作。
表、列顺序与类型、nullability、default、主键/唯一/FK 约束或应用索引任一不一致，都会在
修改前失败；不提供历史结果库的原地升级或迁移。

`logical_requests` 每行是一个 workload 需求的最终事实；重试复用 `request_id`。
`request_results` 为兼容保留表名，但每行实际是一条 attempt fact，以 `attempt_id` 为主键。
headline total/throughput/goodput 读取 logical request；attempt/retry 单独统计。
`arrival_facts` 追加保存没有兑现的 Permit 等到达事实，使 unmet permit 不需要从请求结果
推断。最终计数作为带公式版本的 metric points 保存，报告和远端 projection 可重新读取。

`trials` 同时保存 Trial 开始时冻结的 `projection_policy_json`、策略/公式版本，以及 measured
阶段边界 `measured_start_ns/measured_end_ns` 和 `steady_duration_ns`。overall denominator、occupancy、
并发、throughput 和重投影都读取同一 measured interval。

| 表 | 事实角色 |
|---|---|
| `runs` | Run 状态、effective config、provenance manifest 和中断信息；正式结果为 `completed`，未完整执行为 `interrupted` |
| `trials` | Trial 状态、workload/selection、projection policy/version、diagnostics 和 measured/steady bounds |
| `logical_requests` | 每个 Logical Request 的唯一终态与 attempt/retry 计数 |
| `request_results` | 每个 Attempt 的协议结果、时间、token 和流式样本 |
| `arrival_facts` | Unmet Permit 等 append-only 到达事实 |
| `session_results` | Session 开始、终态和持续时间事实 |
| `metric_points` | 带 `formula_version`、availability/reason 和 valid/expected/missing counts 的可查询派生指标；不可用值为 NULL |
| `result_outbox` | Run 完成时冻结的远端投递工作 |
| `post_process_executions` | export/sync 的 append-only 执行历史 |

`TrialProjection` 只有在 summary、quality、当前公式 metric points、diagnostics 和 measured/steady evidence
全部写入成功后才把 Trial 标记为 completed；事务失败不会留下“completed 但结果不完整”的状态。
运行时 `TrialProjection` 使用同一 typed request 和冻结 policy 生成 metric points，并保留原始事实与版本信息。

配置、manifest、diagnostics 和 selection 使用 JSON 文本列；ITL 长期按 attempt 保存为
`itl_ns_json`。新的写入不持久化过程性的 `token_offsets_json`。Run manifest 在压测前
冻结，之后每次 export/sync 追加 `post_process_executions`，不会覆盖原 Run。

schema v5 不提供旧 schema 原地迁移；未来结构升级必须 copy-on-write 并校验事实表 row count/hash。
完整兼容策略见 [ADR-0003](../adr/0003-version-result-schema-and-reprojection.md)。
