# run

```bash
uv run perf-benchmark run --config case.toml
uv run perf-benchmark run --config case.toml --set workload.concurrency=8
uv run perf-benchmark run --config case.toml --debug --log-file logs/run.log
```

TOML 可选；基本 smoke run 可全部使用直接参数：

```bash
uv run perf-benchmark run \
  --base-url http://127.0.0.1:8000 \
  --model your-model \
  --dataset-path data/chat.jsonl \
  --dataset-reader jsonl \
  --dataset-adapter openai-messages \
  --dataset-builder independent-request \
  --work-dir work/fixed \
  --workload-kind fixed-concurrency \
  --concurrency 8 \
  --duration-s 120 \
  --result-db results/run.db \
  --cpu "Intel Xeon Platinum 8468V" \
  --gpu "NVIDIA H20" --gpu-count 8 --engine vllm
```

## 配置入口

普通 `run --help` 只列出稳定的高频直接参数。高级字段使用 canonical dotted path：

```bash
uv run perf-benchmark run --config case.toml \
  --set selection.measured_count=1000 \
  --set 'quality.capacity=[{metric="ttft_p95",operator="<=",threshold=1000}]'
```

完整字段目录可按 section 查询：

```bash
uv run perf-benchmark run --help-config
uv run perf-benchmark run --help-config dataset
```

覆盖顺序为 `直接 CLI > 后出现的 --set > 先出现的 --set > TOML > 模型默认值`。
TOML 相对路径以 Case 目录为基准，纯 CLI 相对路径以当前工作目录为基准。布尔直接参数使用成对
`--stream/--no-stream` 和 `--shared-prefix/--no-shared-prefix`。

Metadata 可使用 `--cpu`、`--gpu`、`--gpu-count`、`--engine` 等直接参数，也可使用
`--metadata KEY=VALUE ...`。所有值最终经过严格 Pydantic 校验。

API key 只通过 `PERF_TARGET_API_KEY` 注入，不存在 API-key CLI 参数。

## 终端输出

`run` 输出人类可读的计划、Trial 进度和最终报告。输出重定向时不显示动态进度条。
`results.reporters = []` 会关闭终端 Reporter，不影响 SQLite 事实写入。
