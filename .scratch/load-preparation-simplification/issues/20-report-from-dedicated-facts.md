# 20 — Read Reports and Projections from Dedicated Facts

**What to build:** Keep Result Projection, reporting, export, and remote delivery functional after generic manifests are removed by querying only specialized persisted facts.

**Blocked by:** 19 — Replace Generic Manifests with Dedicated Run Facts.

**Status:** resolved

- [x] Trial and Run Result Projections consume Persisted Run Facts and explicit projection contracts without generic manifest JSON.
- [x] Reports show effective configuration, target identity, artifact references, Allocation, scheduling, diagnostics, and metrics from dedicated facts.
- [x] Export and remote payloads no longer include or expect a generic manifest.
- [x] Identical facts and projection contract produce one idempotent Result Projection; changed formulas produce a coexisting projection.
- [x] Report/export/sync failures remain independent Post-process Executions and never change completed Run or projection status.
- [x] Reprojection and export succeed after Prepared Dataset, Selection, Prepared Workload, and media bytes are removed.
- [x] Tests cover fixed/adaptive reports, HTML/console/export, remote payloads, repeated projection, and sanitized incomplete-Run diagnostics.

**Answer:** Reports now read a dedicated `ReportFacts` seam backed by `runs`, `run_artifacts`, `trials`, and `scheduling_facts`; projection payloads carry effective configuration and typed run/trial facts. HTML, console, CSV/XLSX export, and MySQL delivery no longer use a generic manifest. Post-process executions remain projection-scoped and independently recorded.

**Verification:** `127 passed` across result store, trial projection, lifecycle, report/export, result projection, sync, console, adaptive, and fixed-allocation regressions; Ruff, compileall, and scoped `git diff --check` pass. Repository-wide diff check still reports an unrelated pre-existing blank line in `tests/test_health_diagnostics.py`.
