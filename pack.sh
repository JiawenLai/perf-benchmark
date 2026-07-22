#!/usr/bin/env bash
set -euo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$project_dir"

uv sync --locked --extra packaging --extra datasets --extra tokenizers --extra huggingface --extra mysql
uv run pyinstaller --clean --noconfirm perf-benchmark.spec
test -f dist/perf-benchmark/_internal/perf_benchmark/results/reporting/report_template.html
test -f dist/perf-benchmark/_internal/perf_benchmark/repository/tokenizer/index.json
test -f dist/perf-benchmark/_internal/perf_benchmark/repository/tokenizer/deepseek-v4/tokenizer.json
test -f dist/perf-benchmark/_internal/perf_benchmark/repository/tokenizer/kimi-k2-5/tool_declaration_ts.py

bundle_data="${PERF_BENCHMARK_BUNDLE_DATA:-}"
if [[ -n "$bundle_data" ]]; then
    if [[ ! -d "$bundle_data" ]]; then
        echo "PERF_BENCHMARK_BUNDLE_DATA is not a directory: $bundle_data" >&2
        exit 2
    fi
    cp -R "$bundle_data" "dist/perf-benchmark/data"
fi

archive="${PERF_BENCHMARK_ARCHIVE:-dist/perf-benchmark.zip}"
rm -f "$archive"
uv run python -m zipfile -c "$archive" dist/perf-benchmark
echo "Created $archive"
