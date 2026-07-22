# run

```bash
uv run perf-benchmark run --config case.toml
uv run perf-benchmark --debug run --config case.toml
uv run perf-benchmark run --config case.toml --set workload.concurrency=8
```

启动顺序为模型预检与解析、数据集 prepare/cache、selection、Run/Trial。Run ID 由系统生成，不能从 metadata 或 CLI 指定。

## 终端显示

运行开始时先打印测试计划，包括目标模型和接口、数据集、workload、采样方式、Trial 数量及结果目的地：

```text
Benchmark Plan
Target    model-a · openai-chat · http://127.0.0.1:8000/v1/chat/completions
Dataset   data.jsonl · jsonl/openai-messages · independent
Workload  fixed-concurrency · concurrency=8
Sampling  first · count=1000 · order=preserve
Trials    3 trials · concurrency sweep
Results   local+remote · results/run.db
```

每个 Trial 开始时明确打印当前位置和当前 workload 参数：

```text
Trial 2/3 · fixed-concurrency · concurrency=8 · 1000 requests
```

随后使用 Rich 进度条显示完成量、成功/失败数、处理速度、已运行时间和预计剩余时间。进度条会适配当前终端宽度，不使用旧式 `requests[10/10]` 前缀。

输出重定向到文件时不打印动态进度条，但保留测试计划、Trial 信息和最终报告。设置 `output.console = false` 会关闭全部终端报告。
