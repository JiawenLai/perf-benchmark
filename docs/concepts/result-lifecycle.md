# 结果生命周期

请求、Attempt、Session 和 Trial 事实持续写入 `results.database` 指定的 canonical SQLite。
`metric_samples` 只在 Trial 期间使用，Trial 完成后聚合为带 `formula_version` 的
`metric_points`，临时样本随后删除。

本地 SQLite 不能被 Reporter、Exporter 或 Result Sink 关闭、替换或删除。这些 Plugin
在 benchmark 结束并提交指标后按顺序只读事实，每次执行的状态、产物和哈希也回写为
Post-process Execution 事实。
