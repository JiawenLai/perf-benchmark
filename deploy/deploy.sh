#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: bash deploy/deploy.sh [OPTIONS]

  --port PORT                  Local Workbench port (default 8088)
  --grafana on|off             Start Grafana under /grafana/ (default off)
  --trace-mode MODE            benchmark, observe or debug (default benchmark)
  --trace-sample-rate RATE     Decimal from 0 to 1 (default 0.01)
  --help                       Show this help

Set GRAFANA_ADMIN_PASSWORD to enable Grafana. The script reads deploy/.env
or the trusted shell file at DEPLOY_ENV_FILE before applying CLI options.
EOF
}

fail() { printf '%s\n' "$1" >&2; exit 2; }

base=$(cd "$(dirname "$0")" && pwd)
environment_file=${DEPLOY_ENV_FILE:-$base/.env}
if [[ -f "$environment_file" ]]; then
  set -a
  source "$environment_file"
  set +a
fi

port=${WORKBENCH_PORT:-8088}
grafana=${WORKBENCH_GRAFANA:-off}
trace_mode=${PERF_WORKBENCH_TRACE_MODE:-benchmark}
sample_rate=${PERF_WORKBENCH_TRACE_SAMPLE_RATE:-0.01}
while [[ $# -gt 0 ]]; do
  case "$1" in
    --help|-h) usage; exit 0 ;;
    --port|--grafana|--trace-mode|--trace-sample-rate)
      [[ $# -ge 2 && $2 != --* ]] || fail "Missing value for $1"
      case "$1" in
        --port) port=$2 ;;
        --grafana) grafana=$2 ;;
        --trace-mode) trace_mode=$2 ;;
        --trace-sample-rate) sample_rate=$2 ;;
      esac
      shift 2 ;;
    *) fail "Unknown option: $1 (see --help)" ;;
  esac
done

[[ $port =~ ^[1-9][0-9]{0,4}$ ]] && ((port <= 65535)) || fail '--port must be an integer from 1 to 65535'
case "$trace_mode" in
  benchmark|observe|debug) ;;
  *) fail '--trace-mode must be benchmark, observe or debug' ;;
esac
[[ $sample_rate =~ ^(0([.][0-9]+)?|[.][0-9]+|1([.]0+)?)$ ]] || fail '--trace-sample-rate must be a decimal from 0 to 1'

export WORKBENCH_PORT="$port"
WORKBENCH_PUBLIC_URL=${WORKBENCH_PUBLIC_URL:-http://127.0.0.1:$port}
export WORKBENCH_PUBLIC_URL=${WORKBENCH_PUBLIC_URL%/}
export PERF_WORKBENCH_TRACE_MODE="$trace_mode" PERF_WORKBENCH_TRACE_SAMPLE_RATE="$sample_rate"
case "$grafana" in
  on)
    : "${GRAFANA_ADMIN_PASSWORD:?Set GRAFANA_ADMIN_PASSWORD in deploy/.env or the environment}"
    export OBSERVATION_GRAFANA_ENABLED=true
    export WORKBENCH_GRAFANA_URL="$WORKBENCH_PUBLIC_URL/grafana"
    export WORKBENCH_GRAFANA_HEALTH_URL=http://observation:3000/grafana/api/health
    export GF_SERVER_ROOT_URL="$WORKBENCH_GRAFANA_URL/" ;;
  off)
    export OBSERVATION_GRAFANA_ENABLED=false
    export WORKBENCH_GRAFANA_URL= WORKBENCH_GRAFANA_HEALTH_URL= ;;
  *) fail '--grafana must be on or off' ;;
esac

# Load the settings once so the child scripts keep the resolved CLI values.
export DEPLOY_ENV_FILE=/dev/null OBSERVATION_PRIVATE=true
bash "$base/benchmark/deploy.sh" up
bash "$base/observation/deploy.sh" up full
printf 'Workbench: %s/\nTrace: %s (sample rate %s)\n' "$WORKBENCH_PUBLIC_URL" "$trace_mode" "$sample_rate"
