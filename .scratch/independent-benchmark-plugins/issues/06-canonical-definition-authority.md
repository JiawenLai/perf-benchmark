# 06 — Make Benchmark Definition the sole composition authority

**What to build:** after all official capabilities use executable independent Plugins, contract the
former public composition model so Benchmark Definition, Catalog, Activations, Contract Bindings, and
Run Snapshot are the only configuration and provenance authority across CLI, Web, and headless Runs.

**Blocked by:** 02 — Complete official Dataset and Selection Plugins; 03 — Complete the official Workload Plugin roster; 04 — Complete the official Protocol Plugin roster; 05 — Complete official Delivery Plugins.

**Status:** ready-for-agent

- [ ] Remove public multi-Slot composition, Plugin-name-tail dispatch, generic kind-switch factories, and Component Graph fallback authority.
- [ ] Remove legacy top-level configuration, aliases, translation, migration, and silent fallback branches.
- [ ] Missing or excessive Contract providers fail explicitly; no provider is inferred from name, install order, or defaults outside its schema.
- [ ] CLI overrides can modify only existing Activations and cannot create, select, or replace a Plugin implicitly.
- [ ] CLI, Web, and headless Runs compile one Benchmark Definition through the same composition root.
- [ ] Run Snapshot, provenance, hashes, diagnostics, and installed Plugin listings use the public Plugin Set rather than private component fragments.
- [ ] Import-boundary and source searches prove obsolete public composition paths are gone.
- [ ] All focused configuration, component-freeze, runtime-handoff, CLI, and Web tests pass after contraction.
