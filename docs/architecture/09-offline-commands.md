# 辅助命令

重构版不负责把外部数据集转换、脱敏、重采样或写回另一种数据格式。数据集通过
`Reader -> Adapter -> Builder` 直接进入 prepared snapshot，随后由运行时消费。

保留的辅助命令只观察或编排核心执行链：

```text
stats                 -> prepare -> bounded statistics -> stdout/HTML
profile-generation    -> prepare -> generation profile JSON
run-plan              -> validate and execute run/export jobs
discover-comparisons  -> result DB -> deterministic run-plan JSON
schema                -> effective configuration JSON schema
```

`stats` 和 `profile-generation` 使用 run-scoped prepared dataset，并在命令结束时释放临时
工作库；它们不会生成可供运行时继续使用的数据副本。`run-plan` 与
`discover-comparisons` 只处理运行和报告编排，不修改数据集内容。

数据集格式或字段语义的支持应实现为 Reader/Adapter，直接输出统一的
`NormalizedRequest(ModelInput)`，而不是新增离线转换命令。

## 源码锚点

- `perf_benchmark/cli/runtime.py`
- `perf_benchmark/cli/commands/dataset_stats.py`
- `perf_benchmark/cli/commands/generation_profile.py`
- `perf_benchmark/cli/commands/run_plan.py`
- `perf_benchmark/cli/commands/comparison_discovery.py`
