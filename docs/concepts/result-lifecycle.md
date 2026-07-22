# 结果生命周期

请求和会话事实写入 SQLite。`metric_samples` 只在 Trial 期间使用，Trial 完成后聚合为带 `formula_version` 的 `metric_points`；临时样本随后删除。

`save_local=false` 时，运行期间仍使用 `output.result_db` 作为临时事实库；远端推送成功后删除该临时库，失败则保留以便排查和重试。
