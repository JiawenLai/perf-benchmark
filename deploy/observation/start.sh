#!/bin/sh
set -eu
OBSERVATION_PROFILE="${OBSERVATION_PROFILE:-minimal}"
export OBSERVATION_PROFILE
# Initialize only this platform's data directories; preserve existing contents.
if [ "$OBSERVATION_PROFILE" = direct ]; then
  set -- prometheus
else
  set -- alloy tempo prometheus loki pyroscope grafana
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
root = Path("/opt/observation")
if profile != "direct":
    render(root / "templates", "/etc/grafana", os.environ["WORKBENCH_PUBLIC_URL"],
           os.environ.get("WORKBENCH_INTERNAL_URL", "http://results:8088"),
           datasource_filename=datasource_filename(profile),
           grafana_database=Path(os.environ["GF_PATHS_DATA"]) / "grafana.db")
    Path("/etc/observation/config.alloy").write_text((root / alloy_filename(profile)).read_text())
Path("/etc/supervisord.conf").write_text(render_supervisor((root / "supervisord.conf").read_text(), profile))
PY
export GF_SERVER_ROOT_URL="${GF_SERVER_ROOT_URL:-${WORKBENCH_PUBLIC_URL%/}/grafana/}"
exec supervisord -c /etc/supervisord.conf
