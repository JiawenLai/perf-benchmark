#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
hub_stage=.build/benchmark-hub
hub_wheel=$hub_stage/benchmark_hub-0.1.0-py3-none-any.whl
if [ ! -f "$hub_wheel" ] || [ ! -f "$hub_stage/manifest.json" ]; then
  echo 'Missing benchmark-hub 0.1.0 release input. Prepare it from the shared source:' >&2
  echo '  python3 /path/to/benchmark-hub/tools/release.py --target /path/to/perf-benchmark-refactored' >&2
  echo 'See docs/benchmark-hub.md; existing staged wheels are never rebuilt implicitly.' >&2
  exit 2
fi
out_dir=dist
read_out_dir=0
for argument in "$@"; do
  if [ "$read_out_dir" -eq 1 ]; then
    out_dir=$argument
    read_out_dir=0
  else
    case "$argument" in
      --out-dir|-o) read_out_dir=1 ;;
      --out-dir=*) out_dir=${argument#--out-dir=} ;;
      -o?*) out_dir=${argument#-o} ;;
    esac
  fi
done
uv lock --check
python3 scripts/check-benchmark-hub.py
(cd frontend && npm ci --omit=peer && npm run build)
test -f perf_benchmark/app/workbench/index.html
uv build "$@"
mkdir -p "$out_dir"
cp "$hub_wheel" "$out_dir/"
cp "$hub_stage/manifest.json" "$out_dir/benchmark-hub-manifest.json"
