# SQLite 结果库

SQLite 是本地唯一事实库。主要表包括 runs/trials、request_results、session_results、metric_points、result_outbox、post_process_results 和 schema_info。

配置、manifest、diagnostics 和 selection 使用 JSON 文本列；ITL 长期保存为 `itl_ns_json`。新的写入不持久化过程性的 `token_offsets_json`。
