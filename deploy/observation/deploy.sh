#!/usr/bin/env bash
set -euo pipefail
base=$(cd "$(dirname "$0")" && pwd)
environment_file=${DEPLOY_ENV_FILE:-$base/../.env}
if [[ -f "$environment_file" ]]; then
  set -a; source "$environment_file"; set +a
fi
export OBSERVATION_NETWORK=${OBSERVATION_NETWORK:-perf-observation}
export WORKBENCH_PUBLIC_URL=${WORKBENCH_PUBLIC_URL:-http://127.0.0.1:${WORKBENCH_PORT:-8088}}
export WORKBENCH_PUBLIC_URL=${WORKBENCH_PUBLIC_URL%/}
if ! docker compose version >/dev/null 2>&1; then
  echo 'Docker Compose v2 is required (`docker compose`). Install the Compose plugin and retry.' >&2
  exit 2
fi
usage() {
  echo 'Usage: bash deploy/observation/deploy.sh up [minimal|full]|build|status|logs|stop' >&2
  exit 2
}
compose_for() {
  compose=(docker compose -f "$base/compose.yaml")
  if [[ "$1" == "full" ]]; then
    compose+=(-f "$base/compose.full.yaml")
  fi
}
case "${1:-up}" in
  up)
    if [[ $# -gt 2 ]]; then usage; fi
    profile="${2:-minimal}"
    case "$profile" in
      minimal|full) ;;
      *) usage ;;
    esac
    : "${GRAFANA_ADMIN_PASSWORD:?Set GRAFANA_ADMIN_PASSWORD in deploy/.env}"
    mkdir -p "$base/targets" "$base/logs"
    docker network inspect "$OBSERVATION_NETWORK" >/dev/null 2>&1 \
      || docker network create "$OBSERVATION_NETWORK" >/dev/null
    # The command selects the profile. A value in deploy/.env does not turn plain `up` into full.
    export OBSERVATION_PROFILE="$profile"
    compose_for "$profile"
    "${compose[@]}" up -d --build --wait --wait-timeout 180
    echo "Observation ${profile} ready; Grafana diagnostics use $WORKBENCH_PUBLIC_URL/grafana/ after starting Benchmark"
    if [[ "$profile" == "minimal" ]]; then
      echo "Loki and Pyroscope are not started; host ports 3100, 4040, and 9999 are not published. For logs, Nsight import, or profiles: bash deploy/observation/deploy.sh up full"
    fi
    ;;
  build) compose_for minimal; "${compose[@]}" build ;;
  status) compose_for minimal; "${compose[@]}" ps; "${compose[@]}" exec -T observation supervisorctl status ;;
  logs) compose_for minimal; "${compose[@]}" logs --tail=100 observation ;;
  stop) compose_for minimal; "${compose[@]}" stop ;;
  *) usage ;;
esac
