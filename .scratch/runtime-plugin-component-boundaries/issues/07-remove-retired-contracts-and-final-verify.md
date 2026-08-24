# 07 — Remove retired contracts and complete architecture verification

**What to build:** Finish the boundary migration by deleting obsolete graph names, fine-grained
scheduling Slot APIs, compatibility facades, migration code, fallback providers, and stale tests.
Leave one coherent public Plugin model, one Runtime scheduling authority, one observation model, and
one facts-to-projection result path, with documentation and quality gates aligned.

**Blocked by:** 01 — Establish the public Workload Plugin and PluginGraph contract; 02 — Assemble complete Workloads with private Components; 03 — Make LoadEngine the sole Runtime scheduling authority; 04 — Unify Web and headless execution through one Run Host; 05 — Separate Client Health, Target Diagnostics, and Host Telemetry; 06 — Enforce the SQLite Facts and Result Projection boundary

**Status:** ready-for-agent

- [ ] No production caller imports or queries retired scheduling, trial-planner, or warmup-planner graph Slots.
- [ ] No compatibility alias, migration path, fallback provider, name-tail dispatch, or parallel configuration authority remains.
- [ ] Application, CLI, Web, headless, provenance, diagnostics, reports, and tests use PluginGraph terminology for the public graph while preserving required persistent fact semantics.
- [ ] Obsolete implementation-detail tests are removed or replaced by public-behavior and vertical-slice tests.
- [ ] Domain glossary and accepted Runtime/Plugin/Component/Observation ADR match the final implementation.
- [ ] `uv lock --check`, Ruff, compilation, focused vertical-slice tests, non-E2E regression tests, and `git diff --check` pass; Docker-gated E2E status is reported separately.
