# M2 场景包入口

准确性基线的三套场景包都使用仓库里已经存在的配置和样本。本页只列出可打开的路径和可执行命令。工作台用 `--config-root examples` 时，下面的 YAML 会出现在「启动测试」的配置列表里。

从仓库根目录启动：

```bash
uv run perf-benchmark results serve \
  --root /absolute/results \
  --config-root examples \
  --host 127.0.0.1 --port 8088
```

打开 `http://127.0.0.1:8088/` 默认进入 `#/dashboard`。任务中心运行列表是 `http://127.0.0.1:8088/#/runs`。一次 Run 收尾后，请求样本在 `#/runs/<run_id>/requests`。同一服务的 `/benchmarks` 可以选择 Perf 或 Eval。本机 `scripts/start-workbench.sh` 默认通过 `http://127.0.0.1:5001/` 连接 Eval。Docker Compose 的 `EVAL_BENCHMARK_INTERNAL_URL` 默认为 `http://eval-benchmark:5000/`，`EVAL_BENCHMARK_PUBLIC_URL` 默认为 `http://127.0.0.1:5001/`。

## 1. Chat：`gsm8k` 与 `sharegpt`

| 角色 | 路径 | 打开后能看到 |
| --- | --- | --- |
| GSM8K 配置，`normalization.plugin: gsm8k`，`max_concurrency: 1` | [examples/gsm8k-openai.yaml](../examples/gsm8k-openai.yaml) | 单轮 Chat 入口。`data_files` 指向本机 GSM8K test parquet，准备方式见 [用户手册 3.2](user-guide.md) |
| ShareGPT 多轮样本 | [examples/data/sharegpt.jsonl](../examples/data/sharegpt.jsonl) | 一条两轮记录：`id=sharegpt-example`，`conversations` 为 human/gpt 交替 |
| ShareGPT recorded 配置 | [examples/sharegpt-recorded-openai.yaml](../examples/sharegpt-recorded-openai.yaml) | `sharegpt`，`multi_turn: true`，`live_continuation: false`，数据即上一行 JSONL |
| 并发扫描（含 1 与 8） | [examples/scenarios/03-sweep-multiturn-sharegpt.yaml](../examples/scenarios/03-sweep-multiturn-sharegpt.yaml) | `sweep.values: [1, 2, 4, 8, 16]`，同一份 ShareGPT 样本 |

精度入口是 `gsm8k-openai.yaml` 的并发 1。性能档使用上面扫描里的 8；同一列表里还有 1、2、4、16。

```bash
uv run perf-benchmark run examples/sharegpt-recorded-openai.yaml
uv run --extra observation python examples/scenarios/run.py 03-sweep-multiturn-sharegpt --smoke
```

`gsm8k-openai.yaml` 在本机 parquet 和 tokenizer 就绪后用同一条 `perf-benchmark run`。`--smoke` 把扫描缩短为每档 8 个 Session。场景 YAML 启用了 Observation；未安装 `observation` extra 时跳过这条 sweep，直接打开上表 JSONL 即可。校验命令不依赖 Observation：

```bash
uv run pytest tests/e2e/test_m2_scenario_packs.py -q
```

## 2. 长上下文 RAG：`02-sweep-single-longbench`

| 角色 | 路径 | 打开后能看到 |
| --- | --- | --- |
| 扫描配置 | [examples/scenarios/02-sweep-single-longbench.yaml](../examples/scenarios/02-sweep-single-longbench.yaml) | `longbench_v1`，`sweep.values: [1, 2, 4, 8, 16]`，`cache_isolation: none` |
| 可打开样本 | [examples/scenarios/data/longbench_v1.jsonl](../examples/scenarios/data/longbench_v1.jsonl) | 一条合成 `question`。这是格式样例，字段给 `longbench_v1` 使用 |

```bash
uv run --extra observation python examples/scenarios/run.py 02-sweep-single-longbench --smoke
```

Mock 模式使用仓库内 `examples/scenarios/fixtures/tokenizer` 计数。`--real` 仍使用 YAML 里的模型 tokenizer。

缓存对照沿用同一份 JSONL：把该 YAML 的 `cache_isolation` 改为 `salt`，或选择会修改输入文本的 `first_turn_prefix` 再跑一次。salt 需要后端支持；两种模式都需核对实际缓存事实，不能仅凭客户端配置判定隔离成功。未安装 Observation extra 时同样跳过 sweep，打开 JSONL 和 YAML。

## 3. Embedding + Rerank

这两类没有 TTFT/TPOT 表。报告里的输入计数来自服务端 usage；流式生成时间保持 unavailable。

| 角色 | 路径 | 打开后能看到 |
| --- | --- | --- |
| Embedding 配置 | [examples/openai-embeddings.yaml](../examples/openai-embeddings.yaml) | `openai-embeddings`，HTML 写到 `results/openai-embeddings.html` |
| Embedding 样本 | [examples/data/openai-embeddings-small.jsonl](../examples/data/openai-embeddings-small.jsonl) | `id=batch-1`，`input` 为两条文本 |
| Rerank 配置 | [examples/rerank.yaml](../examples/rerank.yaml) | `rerank`，HTML 写到 `results/rerank.html` |
| Rerank 样本 | [examples/data/rerank-small.jsonl](../examples/data/rerank-small.jsonl) | `query` 加 `documents` |
| Rerank usage 配置 | [examples/protocol/rerank-usage.yaml](../examples/protocol/rerank-usage.yaml) | 已合并的协议入口，HTML 写到 `results/rerank-usage.html` |
| Rerank 请求行 | [examples/protocol/data/rerank-random.jsonl](../examples/protocol/data/rerank-random.jsonl) | `query` 加 `documents` |
| 可打开的 usage 样本 | [examples/protocol/samples/rerank-usage.json](../examples/protocol/samples/rerank-usage.json) | `usage.prompt_tokens=48`，`usage.total_tokens=48` |

```bash
uv run perf-benchmark run examples/openai-embeddings.yaml
uv run perf-benchmark run examples/rerank.yaml
uv run perf-benchmark run examples/protocol/rerank-usage.yaml
```

运行前把对应 YAML 的 `base_url`、`model`、`tokenizer_path` 换成目标部署。协议字段说明在 [examples/protocol/README.md](../examples/protocol/README.md)。Run 收尾后的 HTML 在「负载与性能分组」里按服务端 usage 展示输入 token；不要在这两份报告里查找 TTFT/TPOT 表。
