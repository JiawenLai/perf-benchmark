#!/bin/sh
set -eu
OBSERVATION_PROFILE="${OBSERVATION_PROFILE:-minimal}"
OBSERVATION_GRAFANA_ENABLED="${OBSERVATION_GRAFANA_ENABLED:-true}"
export OBSERVATION_PROFILE OBSERVATION_GRAFANA_ENABLED
case "$OBSERVATION_GRAFANA_ENABLED" in
  true|false) ;;
  *) echo 'OBSERVATION_GRAFANA_ENABLED must be true or false' >&2; exit 2 ;;
esac
# Initialize only this platform's data directories; preserve existing contents.
if [ "$OBSERVATION_PROFILE" = direct ]; then
  set -- prometheus
else
  set -- alloy tempo prometheus loki pyroscope
  if [ "$OBSERVATION_GRAFANA_ENABLED" = true ]; then
    . "$(dirname "$0")/grafana-password.sh"
    require_grafana_password "${GF_SECURITY_ADMIN_PASSWORD-}" GF_SECURITY_ADMIN_PASSWORD
    set -- "$@" grafana
  fi
fi
for name do
  mkdir -p "/data/$name"
  chown 10001:10001 "/data/$name"
done
python - <<'PY'
import os
import sys
from pathlib import Path

sys.path.insert(0, "/opt/observation")
from observation_profile import alloy_filename, datasource_filename, parse, render_supervisor
from workbench_links import render

profile = parse(os.environ.get("OBSERVATION_PROFILE"))
grafana = os.environ["OBSERVATION_GRAFANA_ENABLED"] == "true"
root = Path("/opt/observation")
if profile != "direct" and grafana:
    render(root / "templates", "/etc/grafana", os.environ["WORKBENCH_PUBLIC_URL"],
           os.environ.get("WORKBENCH_INTERNAL_URL", "http://results:8088"),
           datasource_filename=datasource_filename(profile),
           grafana_database=Path(os.environ["GF_PATHS_DATA"]) / "grafana.db")
if profile != "direct":
    Path("/etc/observation/config.alloy").write_text((root / alloy_filename(profile)).read_text())
Path("/etc/supervisord.conf").write_text(render_supervisor(
    (root / "supervisord.conf").read_text(), profile, grafana=grafana))
PY
export GF_SERVER_ROOT_URL="${GF_SERVER_ROOT_URL:-${WORKBENCH_PUBLIC_URL%/}/grafana/}"
exec supervisord -c /etc/supervisord.conf
