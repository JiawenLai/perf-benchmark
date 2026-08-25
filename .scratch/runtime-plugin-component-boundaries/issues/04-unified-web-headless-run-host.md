# 04 — Unify Web and headless execution through one Run Host

**What to build:** Make Web and headless entry points submit and observe the same Run Control and
execute the same frozen preparation, Load Execution, fact ingestion, and Result Processing path. The
presentation surface may differ, but lifecycle, scheduling, provenance, diagnostics, and outcomes must
remain equivalent.

**Blocked by:** 03 — Make LoadEngine the sole Runtime scheduling authority

**Status:** resolved

- [x] Web and headless Hosts compile the same Definition and create equivalent frozen PluginGraph and Run Snapshot identities.
- [x] Both entry points use the same preparation, Trial sequencing, LoadEngine execution, cancellation, release, and failure precedence semantics.
- [x] Run Control commands and lifecycle events have one typed contract regardless of the presentation surface.
- [x] Web progress and headless progress are Online Observations only and cannot become alternate metric or scheduling authorities.
- [x] Cross-entry integration tests compare persisted facts, provenance, terminal state, and Result Projection for equivalent Runs.

## Answer

Web and headless share `RunControlService`/`RunControlState` and converge on `run_benchmark`; `WebRunManager` dropped its private `WebRunState` and delegates to the shared Run Control, with `WebRunService`/`HeadlessRunService` as transport adapters. Non-E2E host convergence is covered by `test_run_control`, `test_run_service`, and `test_web_dashboard`; full cross-entry fact/projection comparison remains Docker-gated and is reported separately.
