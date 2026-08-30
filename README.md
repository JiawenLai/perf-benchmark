# perf-benchmark

精简内核固定执行一条八阶段流水线：

    loader -> normalization -> selector -> executor -> scheduler -> metrics -> saver -> exporter

领域对象只有 `Run -> Trial -> Session -> Turn`。Stage Plugin 完整实现一个阶段；runtime 和
scheduler 内部策略负责控制流；Lifecycle Hook 只在稳定生命周期点观察或有限拦截。全局 logging
是固定内核模块，不注册为 Hook。

## Builtin 流程

    openqa-jsonl -> openqa -> token-length -> openai-chat
      -> closed-loop -> standard -> sqlite -> console

一个 Stage 只配置一个 Plugin。Loader 的文件打开、逐行读取和 JSON decode 是 Plugin 私有实现，
不需要为每个内部动作配置 Hook。

## 安装与测试

    uv sync
    uv run pytest -q

默认 E2E 读取 `examples/openqa-ollama.yaml`，但替换为临时 OpenQA 数据、测试 tokenizer、mock
OpenAI SSE 服务和临时 SQLite，因此不要求本地模型服务。

真实 Ollama E2E：

    PERF_BENCHMARK_REAL_E2E=1 uv run pytest -m real_e2e tests/e2e/test_openqa.py -s

## OpenQA + Ollama OpenAI API

目标服务：

    http://127.0.0.1:11434/v1/chat/completions

运行 10 条 OpenQA、固定并发 2：

    uv run perf-benchmark run examples/openqa-ollama.yaml

PyCharm pytest 调试配置：

- Target: `/Users/zcw/.codex/worktrees/38cf/perf-benchmark-refactored/tests/e2e/test_openqa.py`
- Additional Arguments: `-m real_e2e -s`
- Environment: `PERF_BENCHMARK_REAL_E2E=1`
- Working directory: `/Users/zcw/.codex/worktrees/38cf/perf-benchmark-refactored`
- Python interpreter: `/Users/zcw/.codex/worktrees/38cf/perf-benchmark-refactored/.venv/bin/python`

结果写入 `examples/debug/results/openqa.db`。SQLite 只保存四层状态、时间和 metric points，
不保存 prompt、response、凭据或生命周期正文。console exporter 不生成额外文件。

完整责任边界见 [docs/architecture.md](docs/architecture.md)。
