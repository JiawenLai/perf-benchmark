#!/usr/bin/env bash
set -euo pipefail

# 当前版在一个 Run 中创建 5 个 Trial，复现旧版并发/num-prompts 配对：
# 1->10, 2->20, 4->40, 8->80, 16->160；Trial 数据互不重复。
config="$(cd "$(dirname "$0")" && pwd)/openqa-question-answer.toml"
uv run perf-benchmark run --config "$config"
