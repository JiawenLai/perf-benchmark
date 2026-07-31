# run

```bash
uv run perf-benchmark run --config case.toml
uv run perf-benchmark --debug run --config case.toml
uv run perf-benchmark run --config case.toml --set workload.concurrency=8
```

也可以完全不写 TOML：

```bash
uv run perf-benchmark run \
  --base-url http://127.0.0.1:8000 \
  --model your-model \
  --dataset-path data/chat.jsonl \
  --dataset-reader-kind jsonl \
  --dataset-adapter-kind openai-messages \
  --work-dir work/fixed \
  --workload-kind fixed-concurrency \
  --concurrency 8 \
  --duration-s 120 \
  --result-db results/run.db \
  --cpu "Intel Xeon Platinum 8468V" \
  --gpu "NVIDIA H20" \
  --gpu-count 8 \
  --engine vllm
```

## CLI 参数如何对应 TOML

每个 TOML 配置路径都会从当前 `EffectiveConfig` Schema 自动生成规范参数：

```text
TOML 路径                        规范 CLI 参数
metadata.cpu                    --metadata-cpu
target.extra_headers            --target-extra-headers
dataset.tokenizer.kind          --dataset-tokenizer-kind
selection.measured_count        --selection-measured-count
workload.max_in_flight_requests --workload-max-in-flight-requests
quality.capacity                --quality-capacity
results.database                --results-database
```

转换规则是把路径中的 `.` 和 `_` 都改成 `-`。因此以后配置模型增加 `section.new_field`，CLI 会自动得到 `--section-new-field`，不需要再维护第二份 argparse 字段清单。测试还会检查 Schema 的每条配置路径都有对应参数。

高频字段提供短别名：

| 短参数 | 等价规范参数 |
|---|---|
| `--base-url` | `--target-base-url` |
| `--model` | `--target-model` |
| `--protocol` | `--target-protocol-kind` |
| `--endpoint` | `--target-protocol-endpoint` |
| `--api-key` | `--target-api-key` |
| `--stream` | `--target-protocol-stream` |
| `--dataset-path` | 本身就是规范参数 |
| `--work-dir` | `--dataset-work-dir` |
| `--concurrency` | `--workload-concurrency` |
| `--request-rate` | `--workload-request-rate` |
| `--max-in-flight-requests` | `--workload-max-in-flight-requests` |
| `--duration-s` | `--workload-duration-s` |
| `--result-db` | `--results-database` |
| `--cpu`、`--gpu`、`--gpu-count`、`--engine` | 对应 `--metadata-*` |

## Metadata 便捷写法

既可以逐项传入：

```bash
--cpu "Intel Xeon" --gpu "NVIDIA H20" --gpu-count 8 --engine vllm
```

也可以沿用成组的 `KEY=VALUE` 写法：

```bash
--metadata \
  "cpu=Intel Xeon Platinum 8468V" \
  "gpu=NVIDIA H20" \
  gpu_count=8 \
  replica_count=1 \
  engine=vllm
```

metadata 仍受严格模型校验，旧的 `arch`、`gpu_num`、`replicas`、`backend`、`other_params`、`case_id` 或其他未知字段会报错。

## 布尔、数组和子表

直接参数值使用与 `--set` 相同的 TOML/JSON 解析规则：

```bash
# 布尔值
--target-protocol-stream false

# 数组
--trials-concurrencies '[1, 2, 4, 8, 16]'

# 二维数组
--trials-length-pairs '[[512, 128], [2048, 256]]'

# 判别子表，使用 TOML inline table
--workload-think-time '{ kind = "fixed", seconds = 2.0 }'

# criteria 数组，使用 JSON
--quality-capacity \
  '[{"metric":"ttft_p95","operator":"<=","threshold":1000}]'

# 自定义请求体
--target-extra-body '{ temperature = 0, ignore_eos = true }'
```

字符串通常不需要额外 TOML 引号；包含空格或 Shell 特殊字符时仍要按 Shell 规则引用。

## 与 TOML 混合使用

三层配置的覆盖顺序为：

```text
TOML 文件 < --set PATH=VALUE < 直接 CLI 参数
```

```bash
uv run perf-benchmark run \
  --config base.toml \
  --set workload.concurrency=8 \
  --concurrency 16
```

最终并发为 16。推荐把稳定、复杂的配置放在 TOML，把 CI 矩阵或临时变化的字段通过直接参数覆盖。

启动顺序为配置合并与校验、模型预检与解析、数据集 prepare/cache、selection、Run/Trial。Run ID 由系统生成，不能从 metadata 或 CLI 指定。

## 终端显示

运行开始时先打印测试计划，包括目标模型和接口、数据集、workload、采样方式、Trial 数量及结果目的地：

```text
Benchmark Plan
Target    model-a · openai-chat · http://127.0.0.1:8000/v1/chat/completions
Dataset   data.jsonl · jsonl/openai-messages · independent
Workload  fixed-concurrency · concurrency=8
Selection first · count=1000 · order=preserve
Trials    3 trials · concurrency sweep
Results   local+remote · results/run.db
```

每个 Trial 开始时明确打印当前位置和当前 workload 参数：

```text
Trial 2/3 · fixed-concurrency · concurrency=8 · 1000 requests
```

随后使用 Rich 进度条显示完成量、成功/失败数、处理速度、已运行时间和预计剩余时间。进度条会适配当前终端宽度，不使用旧式 `requests[10/10]` 前缀。

输出重定向到文件时不打印动态进度条，但保留测试计划、Trial 信息和最终报告。设置
`results.reporters = []` 会关闭终端 Reporter，不影响 SQLite 事实写入。
