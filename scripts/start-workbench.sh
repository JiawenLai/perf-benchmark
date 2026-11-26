#!/usr/bin/env bash
# Start the local results workbench. Additional results serve options override the defaults.
set -euo pipefail
cd "$(dirname "$0")/.."

export EVAL_BENCHMARK_INTERNAL_URL="${EVAL_BENCHMARK_INTERNAL_URL:-http://127.0.0.1:5001/}"
export EVAL_BENCHMARK_PUBLIC_URL="${EVAL_BENCHMARK_PUBLIC_URL:-http://127.0.0.1:5001/}"
export PERF_WORKBENCH_WORK_ROOT="${PERF_WORKBENCH_WORK_ROOT:-$PWD}"

mkdir -p results workbench-configs "$PERF_WORKBENCH_WORK_ROOT/datasets"
exec .venv/bin/perf-benchmark results serve \
    --root results --config-root workbench-configs --host 127.0.0.1 --port 8088 "$@"
