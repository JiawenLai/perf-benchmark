#!/usr/bin/env bash
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: bash deploy/deploy.sh [OPTIONS]

  --port PORT                  Local Workbench port (default 8088)
  --grafana on|off             Start Grafana under /grafana/ (default on)
  --trace-mode MODE            benchmark, observe or debug (default benchmark)
  --trace-sample-rate RATE     Decimal from 0 to 1 (default 0.01)
  --help                       Show this help

Set GRAFANA_ADMIN_PASSWORD to supply the initial password. Otherwise the first
start saves a private random password in deploy/.env.grafana-password.
The script reads deploy/.env or DEPLOY_ENV_FILE before applying CLI options.
EOF
}

fail() { printf '%s\n' "$1" >&2; exit 2; }

initial_grafana_password() (
  set -e
  local path=$1 candidate
  if [[ ! -e $path ]]; then
    umask 077
    candidate=$(mktemp "$path.XXXXXXXX")
    trap 'rm -f "$candidate"' EXIT
    od -An -N32 -tx1 /dev/urandom | tr -d '[:space:]' > "$candidate"
    printf '\n' >> "$candidate"
    # Publish only a complete password. Concurrent starts reuse the same file.
    ln "$candidate" "$path" 2>/dev/null || [[ -f $path ]] || fail "Cannot create $path"
  fi
  [[ -f $path && ! -L $path ]] || fail "Expected a regular password file at $path"
  cat "$path"
)

base=$(cd "$(dirname "$0")" && pwd)
source "$base/observation/grafana-password.sh"
load_deploy_env "${DEPLOY_ENV_FILE:-$base/.env}"

port=${WORKBENCH_PORT:-8088}
grafana=${WORKBENCH_GRAFANA:-on}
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
    if [[ -z ${GRAFANA_ADMIN_PASSWORD+x} ]]; then
      password_file="$base/.env.grafana-password"
      GRAFANA_ADMIN_PASSWORD=$(initial_grafana_password "$password_file")
      export GRAFANA_ADMIN_PASSWORD
      printf 'Grafana initial password file: %s\n' "$password_file"
    fi
    require_grafana_password "${GRAFANA_ADMIN_PASSWORD-}" GRAFANA_ADMIN_PASSWORD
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
