#!/usr/bin/env bash
# AC7b/c tool_content gates. Default `uv run pytest` deselects @pytest.mark.slow.
# Paste this output on PRs that change the tool_content hot path, preparation, or AC7 tests.
set -euo pipefail
cd "$(dirname "$0")/.."
exec uv run pytest -m slow tests/pipeline/test_tool_content_perf.py -q -s
