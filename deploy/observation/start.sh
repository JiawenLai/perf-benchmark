#!/bin/sh
set -eu
# Initialize only this platform's data directories; preserve existing contents.
for name in alloy tempo prometheus loki pyroscope grafana; do
  mkdir -p "/data/$name"
  chown 10001:10001 "/data/$name"
done
OBSERVATION_PROFILE="${OBSERVATION_PROFILE:-minimal}"
export OBSERVATION_PROFILE
python - <<'PY'
import os
import sys
from pathlib import Path

sys.path.insert(0, "/opt/observation")
from observation_profile import alloy_filename, datasource_filename, parse, render_supervisor
from workbench_links import render

profile = parse(os.environ.get("OBSERVATION_PROFILE"))
root = Path("/opt/observation")
render(root / "templates", "/etc/grafana", os.environ["WORKBENCH_PUBLIC_URL"],
       os.environ.get("WORKBENCH_INTERNAL_URL", "http://results:8088"),
       datasource_filename=datasource_filename(profile))
Path("/etc/supervisord.conf").write_text(render_supervisor((root / "supervisord.conf").read_text(), profile))
Path("/etc/observation/config.alloy").write_text((root / alloy_filename(profile)).read_text())
PY
export GF_SERVER_ROOT_URL="${WORKBENCH_PUBLIC_URL%/}/grafana/"
exec supervisord -c /etc/supervisord.conf
