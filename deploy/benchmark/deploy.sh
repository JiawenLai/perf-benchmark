#!/usr/bin/env bash
set -euo pipefail
base=$(cd "$(dirname "$0")" && pwd)
case "${1:-up}" in
  up|build)
    hub_stage="$base/../../.build/benchmark-hub"
    if [[ ! -f "$hub_stage/benchmark_hub-0.1.0-py3-none-any.whl" || ! -f "$hub_stage/manifest.json" ]]; then
      echo 'Missing benchmark-hub 0.1.0 release input. Prepare it from the shared source:' >&2
      echo '  python3 /path/to/benchmark-hub/tools/release.py --target /path/to/perf-benchmark-refactored' >&2
      echo 'See docs/benchmark-hub.md; existing staged wheels are never rebuilt implicitly.' >&2
      exit 2
    fi
    ;;
esac
environment_file=${DEPLOY_ENV_FILE:-$base/../.env}
if [[ -f "$environment_file" ]]; then
  set -a; source "$environment_file"; set +a
fi
export OBSERVATION_NETWORK=${OBSERVATION_NETWORK:-perf-observation}
export WORKBENCH_PUBLIC_URL=${WORKBENCH_PUBLIC_URL:-http://127.0.0.1:${WORKBENCH_PORT:-8088}}
export WORKBENCH_PUBLIC_URL=${WORKBENCH_PUBLIC_URL%/}
export BENCHMARK_CONFIG=${BENCHMARK_CONFIG:-$base/config}
export BENCHMARK_DATA=${BENCHMARK_DATA:-$base/../data}
export BENCHMARK_TOKENIZER=${BENCHMARK_TOKENIZER:-$base/../tokenizer}
export BENCHMARK_UID=${BENCHMARK_UID:-$(id -u)} BENCHMARK_GID=${BENCHMARK_GID:-$(id -g)}
if ! docker compose version >/dev/null 2>&1; then
  echo 'Docker Compose v2 is required (`docker compose`). Install the Compose plugin and retry.' >&2
  exit 2
fi
case "$(uname -m)" in
  x86_64|amd64) BENCHMARK_PLATFORM=linux/amd64 ;;
  aarch64|arm64) BENCHMARK_PLATFORM=linux/arm64 ;;
  *)
    echo "Unsupported machine $(uname -m). Expected x86_64 or arm64." >&2
    exit 2
    ;;
esac
export BENCHMARK_PLATFORM
# A leftover DOCKER_DEFAULT_PLATFORM=linux/amd64 on Apple Silicon runs the image under emulation.
export DOCKER_DEFAULT_PLATFORM="$BENCHMARK_PLATFORM"
compose=(docker compose -f "$base/compose.yaml")
usage() {
  echo 'Usage: bash deploy/benchmark/deploy.sh up [web-start]|build|status|smoke|stop' >&2
  exit 2
}
# web-start is the only switch. A value in deploy/.env cannot turn plain `up` into it.
web_start=0
case "${1:-up}" in
  up)
    if [[ $# -gt 2 ]]; then usage; fi
    case "${2:-}" in
      "") ;;
      web-start)
        compose+=(-f "$base/compose.web-start.yaml")
        web_start=1
        ;;
      *) usage ;;
    esac
    for path in "$BENCHMARK_CONFIG" "$BENCHMARK_DATA" "$BENCHMARK_TOKENIZER"; do
      [[ "$path" = /* ]] || { echo 'Use absolute host paths' >&2; exit 2; }
      mkdir -p "$path"
    done
    mkdir -p "$base/../observation/targets" "$base/../observation/logs"
    [[ -f "$BENCHMARK_CONFIG/run.yaml" ]] || cp "$base/run.yaml" "$BENCHMARK_CONFIG/run.yaml"
    docker network inspect "$OBSERVATION_NETWORK" >/dev/null 2>&1 \
      || docker network create "$OBSERVATION_NETWORK" >/dev/null
    "${compose[@]}" build
    # Named volumes hide the image's /work tree. Create the results root before
    # the read-only results service resolves it, and make the sealing dir writable
    # by the host uid used for both containers.
    "${compose[@]}" run --rm --no-deps -T --user 0:0 --entrypoint sh benchmark -c \
      'mkdir -p /work/results /work/cache/perf-benchmark/result-sealing /work/logs /work/targets && chmod a+rwX /work /work/results /work/cache /work/cache/perf-benchmark /work/cache/perf-benchmark/result-sealing /work/logs /work/targets'
    "${compose[@]}" up -d --wait --wait-timeout 180
    "${compose[@]}" exec -T benchmark perf-benchmark --help >/dev/null
    echo "Workbench ready: $WORKBENCH_PUBLIC_URL/ opens #/dashboard (Cobalt overview; no synthetic performance charts)."
    echo "Official results: $WORKBENCH_PUBLIC_URL/#/runs"
    echo 'Grafana stays inside the workbench diagnostics page when Observation is up.'
    echo 'The runs list stays empty until a database is written under /work/results.'
    echo 'A local mock in examples/scenarios/debug is not scanned. Next: bash deploy/benchmark/deploy.sh smoke'
    echo 'Benchmark toolbox: docker exec -it perf-benchmark bash'
    if [[ "$web_start" -eq 1 ]]; then
      echo "Web start Run is on: $WORKBENCH_PUBLIC_URL/#/control"
      echo 'results serves --config-root /work/config and can write /work/results.'
      echo 'Select a YAML there. The returned id is a process handle, not the Run ID.'
    else
      echo 'Web start is off. #/control stays read-only and POST /api/control/* is unavailable.'
      echo 'Start runs in the toolbox: docker exec -it perf-benchmark bash'
      echo 'To enable web start: bash deploy/benchmark/deploy.sh up web-start'
    fi
    ;;
  smoke)
    "${compose[@]}" exec -T benchmark python /opt/perf-benchmark/examples/scenarios/run.py \
      02-sweep-single-longbench --smoke --results-dir /work/results
    if command -v curl >/dev/null 2>&1; then
      body=$(curl -fsS "$WORKBENCH_PUBLIC_URL/api/runs")
    elif command -v python3 >/dev/null 2>&1; then
      body=$(python3 -c 'import urllib.request; print(urllib.request.urlopen("'"$WORKBENCH_PUBLIC_URL"'/api/runs", timeout=30).read().decode())')
    else
      echo 'Install curl or python3 to verify the workbench API' >&2
      exit 2
    fi
    printf '%s\n' "$body"
    grep -q '02-sweep-single-longbench' <<<"$body"
    echo "Workbench lists the smoke run: $WORKBENCH_PUBLIC_URL/#/runs"
    ;;
  build) "${compose[@]}" build ;;
  status) "${compose[@]}" ps ;;
  stop) "${compose[@]}" stop ;;
  *) usage ;;
esac
