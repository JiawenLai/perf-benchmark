# architecture-deepening-v2 map

Status: resolved

| Ticket | Status |
|---|---|
| [01 - Frozen Plugin execution authority](issues/01-establish-frozen-plugin-execution-authority.md) | resolved |
| [02 - Selection Plugin execution](issues/02-migrate-selection-plugin-execution.md) | resolved |
| [03 - Trial and Warmup Planner execution](issues/03-migrate-trial-warmup-planner-execution.md) | resolved |
| [04 - Remove parallel Plugin config](issues/04-remove-parallel-plugin-config-authority.md) | resolved |
| [05 - Canonical Sweep Point Evidence](issues/05-build-canonical-sweep-point-evidence-reader.md) | resolved |
| [06 - Local evidence consumers](issues/06-migrate-local-sweep-evidence-consumers.md) | resolved |
| [07 - Remote and CLI evidence consumers](issues/07-migrate-remote-and-cli-sweep-evidence-consumers.md) | resolved |
| [08 - Remove raw point decoding](issues/08-remove-raw-sweep-point-decoding-paths.md) | resolved |
| [09 - Unified Trial demand arithmetic](issues/09-unify-trial-preparation-demand-arithmetic.md) | resolved |
| [10 - Single and fixed preparation](issues/10-route-single-and-fixed-preparation-through-one-workflow.md) | resolved |
| [11 - Adaptive and length-pair preparation](issues/11-route-adaptive-and-length-pair-preparation-through-workflow.md) | resolved |
| [12 - Preparation identity and memory](issues/12-verify-trial-preparation-identity-and-bounded-memory.md) | resolved |
| [13 - Private Attempt lifecycle](issues/13-extract-private-attempt-lifecycle.md) | resolved |
| [14 - Independent and Session Attempts](issues/14-migrate-independent-and-session-attempt-paths.md) | resolved |
| [15 - Attempt cleanup contract](issues/15-close-attempt-failure-cancellation-and-cleanup-contract.md) | resolved |
| [16 - Final architecture verification](issues/16-final-architecture-verification.md) | resolved |

## Verification

- `uv lock --check`: passed.
- `uv run ruff check perf_benchmark tests`: passed.
- `uv run python -m compileall -q perf_benchmark`: passed.
- `uv run pytest -q --ignore=tests/e2e`: 908 passed, 2 explicitly gated tests skipped.
- `git diff --check`: passed.
- Standards and specification reviews found six blockers; all were remediated and covered by focused tests.
- Docker/network Ollama E2E, MySQL, and the opt-in 100k/1m/2m memory gate were not run in this turn.
