# 04 — Unify Web and headless execution through one Run Host

**What to build:** Make Web and headless entry points submit and observe the same Run Control and
execute the same frozen preparation, Load Execution, fact ingestion, and Result Processing path. The
presentation surface may differ, but lifecycle, scheduling, provenance, diagnostics, and outcomes must
remain equivalent.

**Blocked by:** 03 — Make LoadEngine the sole Runtime scheduling authority

**Status:** ready-for-agent

- [ ] Web and headless Hosts compile the same Definition and create equivalent frozen PluginGraph and Run Snapshot identities.
- [ ] Both entry points use the same preparation, Trial sequencing, LoadEngine execution, cancellation, release, and failure precedence semantics.
- [ ] Run Control commands and lifecycle events have one typed contract regardless of the presentation surface.
- [ ] Web progress and headless progress are Online Observations only and cannot become alternate metric or scheduling authorities.
- [ ] Cross-entry integration tests compare persisted facts, provenance, terminal state, and Result Projection for equivalent Runs.
