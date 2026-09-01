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

`embedding`、`rerank` 本次只有 normalization；与 `openai-chat` 配对会按 `input_kind`
立即失败。

## 安装与测试

    uv sync
    uv run pytest -q

默认 E2E 读取 `examples/openqa-ollama.yaml`，但替换为临时 OpenQA 数据、测试 tokenizer、mock
OpenAI SSE 服务和临时 SQLite，因此不要求本地模型服务。

真实 Ollama E2E：

    PERF_BENCHMARK_REAL_E2E=1 uv run pytest -m real_e2e tests/e2e/test_openqa.py -s

真实大数据 Loader 验证：

    PERF_BENCHMARK_REAL_DATASET=1 uv run pytest -m real_dataset tests/loader/test_real_datasets.py -s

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
不生成额外文件。

完整责任边界见 [docs/architecture.md](docs/architecture.md)。
