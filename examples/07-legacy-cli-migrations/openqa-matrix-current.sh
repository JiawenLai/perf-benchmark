#!/usr/bin/env bash
set -euo pipefail

# 当前版用一份基础 TOML，用 --set 复现旧版并发/num-prompts 配对：
# 1->10, 2->20, 4->40, 8->80, 16->160。每次 Run 都有独立 run_id 和 result_db。
config="$(cd "$(dirname "$0")" && pwd)/openqa-question-answer.toml"
concurrencies=(1 2 4 8 16)
prompts=(10 20 40 80 160)

for index in "${!concurrencies[@]}"; do
  concurrency="${concurrencies[$index]}"
  count="${prompts[$index]}"
  uv run perf-benchmark run --config "$config" \
    --set "workload.concurrency=$concurrency" \
    --set "sampling.count=$count" \
    --set "output.result_db=../../results/openqa-c${concurrency}-n${count}.db"
done
