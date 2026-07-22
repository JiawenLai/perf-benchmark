# 安装与运行环境

要求 Python 3.10 或更高版本。推荐使用 uv 管理环境和锁文件：

```bash
uv sync --locked
uv run perf-benchmark --help
```

开发检查：

```bash
uv run pytest -q
uv run ruff check perf_benchmark tests
```
