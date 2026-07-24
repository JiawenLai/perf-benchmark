# 03 — Terminal export executions

**What to build:** Every export invocation appends an auditable execution with the resolved exporter binding and always reaches a completed or failed terminal status across rendering, publication, hashing, and status recording.

**Blocked by:** 01 — Canonical fresh result schema.

**Status:** resolved

- [x] Repeated exports append distinct executions without mutating the Run manifest.
- [x] Execution facts contain the actual exporter name, version, effective configuration, artifact path, and hash.
- [x] Rendering, atomic publication, and artifact hashing failures record failed terminal executions.
- [x] No failed export path leaves an execution in running state.
- [x] Focused CLI/report tests, Ruff, and compile checks pass.

## Resolution

Export rendering, atomic publication, hashing, and completion now share one exception boundary. A file
read failure after successful rendering is persisted as a failed execution instead of leaving `running`.
Repeated exports prove actual exporter name/version/config, distinct execution IDs, artifact paths and
hashes, while the Run manifest remains frozen. All seven report-export tests, Ruff, and compileall pass.
