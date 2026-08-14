Status: complete
Type: task
Blocked by: 02-deepen-workload-construction, 03-unify-trial-allocation

# Narrow Execution Plan Handoff

Make Execution Plan the sole lifetime owner for preparation artifacts and the highest handoff seam into Load
Execution. Load Execution consumes frozen Trial execution inputs and read-only facts, while plan owns a monotonic
issuance cursor and one idempotent release that preserves primary errors and attaches cleanup diagnostics.

Acceptance:
- Load Execution has no artifact-specific cleanup or preparation reconstruction.
- Repeated release is harmless; primary errors remain primary when cleanup fails.
- Frozen-plan handoff integration and route/execution-plan tests pass.
