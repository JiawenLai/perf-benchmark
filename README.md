# perf-benchmark

精简内核固定执行一条八阶段流水线：

    loader -> normalization -> selector -> executor -> scheduler -> metrics -> saver -> exporter

领域对象只有 `Run -> Trial -> Session -> Turn`。Stage Plugin 完整实现一个阶段；runtime 和
scheduler 内部策略负责控制流；Lifecycle Hook 只在稳定生命周期点观察或有限拦截。全局 logging
是固定内核模块，不注册为 Hook。

## Builtin Plugin

Normalization 当前显式注册：

    openqa, gsm8k, openai-messages, longbench_v1,
    sharegpt, longalpaca, embedding, rerank

典型 chat 流程：

    hf-datasets -> gsm8k/sharegpt/openqa -> token-length -> openai-chat
      -> closed-loop -> standard -> sqlite -> console

一个 Stage 只配置一个 Plugin。常规文本、CSV、JSONL、Parquet 和 Arrow 由 `hf-datasets`
流式加载；顶层 JSON array 使用 `duckdb-json`；XLSX 使用 `excel`。Loader 统一输出受限的
PyArrow RecordBatch，Normalization 随即将正文写入临时 PayloadStore。

Canonical Turn 使用 `input_kind=chat|embedding|rerank` 和
`context_mode=snapshot|recorded|live` 描述执行语义。`snapshot` 的 ref 是完整请求输入；
`recorded` 使用数据集 assistant 回复续接；`live` 使用上一轮实测回复续接。ShareGPT 默认只跑
第一组问答，显式启用 `multi_turn` 后才运行完整对话；`live_continuation` 还要求
`multi_turn=true`。`openai-messages` 只做完整 snapshot 回放，不支持 live continuation。
在 normalization 时优先复用 dataset 中的 `usage`、顶层 token 字段和 message
`token_count`；只有缺失部分才批量调用 tokenizer。

`embedding`、`rerank` 本次只有 normalization；与 `openai-chat` 配对会按 `input_kind`
立即失败。

本地数据集默认同时使用最多 4 个连续文件 shard，并将 raw Arrow 以 Zstandard 压缩写入
系统用户缓存。缓存默认使用 10 GiB LRU；第二次读取相同文件和 loader settings 时直接读取
Arrow cache，同一个完整 cache entry 可以被多个 Run 并发读取。缓存目录和容量可以配置：

```yaml
streaming:
  dataset_cache: true
  dataset_cache_directory: /data/perf-benchmark-cache
  dataset_cache_max_bytes: 10GiB
```

配置目录下会使用版本子目录（当前为 `v1`）；相对路径按配置文件目录解析。缓存可能包含数据集
正文，敏感数据应设置 `dataset_cache: false`。

清理当前未被 Run 使用的缓存：

```bash
uv run perf-benchmark cache clear
uv run perf-benchmark cache clear --config benchmark.yaml
```

第二条命令清理该配置指定的缓存目录。两种命令都会跳过正在读取或构建的 entry。

DuckDB JSON、HF 本地 text/CSV/JSONL/Parquet/Arrow 和 XLSX 使用该路径；远程 HF dataset、
远程 URL 以及本地/远程混合输入继续使用原 streaming reader，不写入跨 Run dataset cache。

## 安装与测试

    uv sync
    uv run pytest -q

默认 E2E 读取 `examples/openqa-ollama.yaml`，但替换为临时 OpenQA 数据、测试 tokenizer、mock
OpenAI SSE 服务和临时 SQLite，因此不要求本地模型服务。

真实 Ollama E2E：

    PERF_BENCHMARK_REAL_E2E=1 uv run pytest -m real_e2e tests/e2e/test_openqa.py -s

真实大数据 Loader 验证：

    PERF_BENCHMARK_REAL_DATASET=1 uv run pytest -m real_dataset tests/loader/test_real_datasets.py -s

真实 SWE normalization 性能验收：

    PERF_BENCHMARK_REAL_DATASET_PERFORMANCE=1 uv run pytest -m real_dataset_performance -s

## OpenQA + Ollama OpenAI API

目标服务：

    http://127.0.0.1:11434/v1/chat/completions

运行 10 条 OpenQA、固定并发 2：

    uv run perf-benchmark run examples/openqa-ollama.yaml

GSM8K、ShareGPT recorded 多轮和 SWE/OpenAI message snapshot 的代表性配置分别位于
`examples/gsm8k-openai.yaml`、`examples/sharegpt-recorded-openai.yaml` 和
`examples/swe-openai-messages.yaml`。

结果写入 `examples/debug/results/openqa.db`。SQLite 只保存四层状态、时间和 metric points，
不保存 prompt、response、凭据或生命周期正文。console exporter 只在终端渲染结果表格，
不生成额外结果文件。dataset cache 是可删除的内部缓存，不属于 Run artifact。

完整责任边界见 [docs/architecture.md](docs/architecture.md)。
