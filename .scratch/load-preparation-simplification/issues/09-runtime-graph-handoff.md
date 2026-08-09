# 09 — Freeze the Runtime Component Graph Handoff

**What to build:** Make Load Execution consume the exact Runtime Component Graph frozen by Workload Preparation while injecting credentials separately from component identity.

**Blocked by:** 08 — Freeze the Preparation Route into the Execution Plan.

**Status:** resolved

- [x] Workload Preparation resolves one credential-free Runtime Component Graph after required target facts are known.
- [x] The Execution Plan owns that immutable graph and Load Execution does not rebuild it from effective configuration.
- [x] Runtime API keys and other credentials are supplied directly to client construction and never retained in the graph or Execution Plan.
- [x] Protocol, middleware, observer, diagnostics, scheduling, reporter, exporter, and sink ordering stays frozen.
- [x] A graph factory or entry-point change after Preparation cannot affect the active Run.
- [x] Tests prove the same bindings/factories cross the Preparation-to-Load Execution boundary without registry resolution.

## Answer

Workload Preparation now freezes the credential-free Runtime Component Graph exactly once
during preparation and passes that graph through the immutable Execution
Plan. Load Execution consumes `plan.component_graph` directly; it does not rebuild the graph
or resolve registries. Trial scheduling derives its runtime bindings from the same frozen graph,
so protocol, middleware, observer, diagnostics, scheduling, reporter, exporter, and sink
ordering remain unchanged. Runtime credentials are injected only into short-lived protocol
client middleware and diagnostics instances, and are excluded from the graph, plan, and
persisted provenance. The handoff test disables graph construction and registry resolution after
preparation, captures the graph received by Load Execution, and verifies the runtime key only
appears on the target request.

Verification:

- focused runtime graph, component, route, protocol, preflight, diagnostics, and profile suite: `66 passed`
- `uv lock --check`: passed
- `uv run ruff check perf_benchmark/application ...`: passed
- `uv run python -m compileall -q perf_benchmark`: passed
- `git diff --check`: passed
