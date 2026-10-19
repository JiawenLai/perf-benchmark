#!/usr/bin/env bash
# Install check: mock LongBench smoke must finish with status=succeeded.
# Same command as docs/user-guide.md section 2. Requires `uv sync --extra observation`.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
log=$(mktemp)
trap 'rm -f "$log"' EXIT
uv run --extra observation python examples/scenarios/run.py 02-sweep-single-longbench --smoke | tee "$log"
python3 - "$log" <<'PY'
import json
import sys

text = open(sys.argv[1], encoding="utf-8").read()
lines = [line for line in text.splitlines() if line.startswith("{")]
if not lines:
    raise SystemExit("smoke produced no JSON summary")
payload = json.loads(lines[-1])
if payload.get("status") != "succeeded":
    raise SystemExit(f"smoke status is {payload.get('status')!r}")
print(f"first-run smoke ok run_id={payload['run_id']}")
print(f"database={payload.get('database', '')}")
print(
    "This file is under examples/scenarios/debug and is not listed by the workbench. "
    "bash deploy/benchmark/deploy.sh smoke writes /work/results for http://127.0.0.1:8088/#/runs"
)
PY
