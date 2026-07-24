# SQLite 结果库

SQLite 是本地唯一事实库。主要表包括 runs/trials、logical_requests、request_results、session_results、metric_points、result_outbox、post_process_executions 和 schema_info。
当前实现只支持从空路径创建 canonical 结果库；`schema_info` 保存唯一的 schema identity。
再次打开同一 canonical 结果库是幂等操作。发现非空且 schema identity 或表结构不兼容的
数据库时会在修改前失败，不提供历史结果库的原地升级或迁移。

`logical_requests` 每行是一个 workload 需求的最终事实；重试复用 `request_id`。
`request_results` 为兼容保留表名，但每行实际是一条 attempt fact，以 `attempt_id` 为主键。
headline total/throughput/goodput 读取 logical request；attempt/retry 单独统计。

配置、manifest、diagnostics 和 selection 使用 JSON 文本列；ITL 长期按 attempt 保存为
`itl_ns_json`。新的写入不持久化过程性的 `token_offsets_json`。Run manifest 在压测前
冻结，之后每次 export/sync 追加 `post_process_executions`，不会覆盖原 Run。
