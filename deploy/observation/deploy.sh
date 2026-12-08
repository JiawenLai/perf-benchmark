#!/usr/bin/env bash
set -euo pipefail
base=$(cd "$(dirname "$0")" && pwd)
source "$base/grafana-password.sh"
load_deploy_env "${DEPLOY_ENV_FILE:-$base/../.env}"
export OBSERVATION_NETWORK=${OBSERVATION_NETWORK:-perf-observation}
export WORKBENCH_PUBLIC_URL=${WORKBENCH_PUBLIC_URL:-http://127.0.0.1:${WORKBENCH_PORT:-8088}}
export WORKBENCH_PUBLIC_URL=${WORKBENCH_PUBLIC_URL%/}
if ! docker compose version >/dev/null 2>&1; then
  echo 'Docker Compose v2 is required (`docker compose`). Install the Compose plugin and retry.' >&2
  exit 2
fi
usage() {
  echo 'Usage: bash deploy/observation/deploy.sh up [minimal|full|direct]|build|status [direct]|logs [direct]|stop [direct]' >&2
  exit 2
}
compose_for() {
  case "$1" in
    direct) compose=(docker compose -f "$base/compose.direct.yaml") ;;
    full) compose=(docker compose -f "$base/compose.yaml" -f "$base/compose.full.yaml") ;;
    minimal) compose=(docker compose -f "$base/compose.yaml") ;;
  esac
  if [[ ${OBSERVATION_PRIVATE:-false} == true ]]; then
    compose+=(-f "$base/compose.private.yaml")
  fi
}
case "${1:-up}" in
  up)
    if [[ $# -gt 2 ]]; then usage; fi
    profile="${2:-minimal}"
    case "$profile" in
      minimal|full|direct) ;;
      *) usage ;;
    esac
    if [[ "$profile" != "direct" ]]; then
      if [[ ${OBSERVATION_GRAFANA_ENABLED:-true} == true ]]; then
        require_grafana_password "${GRAFANA_ADMIN_PASSWORD-}" GRAFANA_ADMIN_PASSWORD
      fi
      mkdir -p "$base/logs"
    fi
    mkdir -p "$base/targets"
    docker network inspect "$OBSERVATION_NETWORK" >/dev/null 2>&1 \
      || docker network create "$OBSERVATION_NETWORK" >/dev/null
    # The command selects the profile. A value in deploy/.env does not turn plain `up` into full.
    export OBSERVATION_PROFILE="$profile"
    compose_for "$profile"
    "${compose[@]}" up -d --build --wait --wait-timeout 180
    if [[ -n ${OBSERVATION_ASCEND_HBM_URLS:-} ]]; then
      "${compose[@]}" exec -T observation python /opt/observation/health.py \
        "--ascend-hbm=$OBSERVATION_ASCEND_HBM_URLS"
    fi
    if [[ "$profile" == "direct" ]]; then
      echo "Observation direct ready; use the Run resource diagnostics in the workbench"
    elif [[ ${OBSERVATION_GRAFANA_ENABLED:-true} == false ]]; then
      echo "Observation ${profile} ready (Grafana disabled)."
    else
      echo "Observation ${profile} ready; Grafana diagnostics use $WORKBENCH_PUBLIC_URL/grafana/ after starting Benchmark"
    fi
    if [[ "$profile" == "minimal" ]]; then
      echo "Loki and Pyroscope are not started; host ports 3100, 4040, and 9999 are not published. For logs or profiles: bash deploy/observation/deploy.sh up full"
    fi
    ;;
  build) compose_for minimal; "${compose[@]}" build ;;
  status|logs|stop)
    if [[ $# -gt 2 || ( $# -eq 2 && "$2" != "direct" ) ]]; then usage; fi
    compose_for "${2:-minimal}"
    case "$1" in
      status) "${compose[@]}" ps; "${compose[@]}" exec -T observation supervisorctl status ;;
      logs) "${compose[@]}" logs --tail=100 observation ;;
      stop) "${compose[@]}" stop ;;
    esac
    ;;
  *) usage ;;
esac
