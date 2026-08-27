# 01 — Execute one independent Plugin Run end to end

**What to build:** one JSONL Dataset, fixed-concurrency Workload, and OpenAI Chat Protocol are
composed as complete independent Plugins and execute one deterministic local Run through the
Benchmark Chassis. Installed source grouping has no `installed` layer, and the same Definition drives
headless, CLI, and Web assembly.

**Blocked by:** None — can start immediately.

**Status:** done

- [x] Every Activation is validated by its Plugin-owned strict schema before preparation or target I/O.
- [x] Every activated Plugin has a canonical manifest and executable factory; no metadata-only factory is accepted.
- [x] The Catalog validates Typed Host Contracts, freezes, and creates explicit Contract Bindings without name-tail dispatch.
- [x] The Run Snapshot records normalized Plugin Set and Contract Binding provenance and remains immutable during the Run.
- [x] One deterministic local Run emits requests and persists complete facts through the canonical Chassis path.
- [x] CLI, Web, and headless surfaces compile the same Benchmark Definition and produce equivalent assembly behavior.
- [x] Installed modules are grouped directly by Dataset, Workload, Protocol, Selection, and Delivery capability, without a nested installed source layer.
- [x] Focused Definition, Catalog, Run Snapshot, local Run, CLI, and Web tests pass.
