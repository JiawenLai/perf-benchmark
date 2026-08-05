# 11 — Remove legacy scheduler and byte interfaces

**What to build:** Complete the contract phase so the repository has one canonical scheduling path
and one canonical MB configuration language, with no permanent compatibility facade that allows new
code to depend on the retired architecture.

**Blocked by:** 10 — Switch application, warmup, and policy identity to the Trial seam.

Status: resolved

- [x] Remove the old independent `decide` loop, controller `drive` interface, Session-specific runner, and all temporary expansion adapters.
- [x] Remove the legacy public `controller=` execution form and update every canonical caller and test to the Trial input interface.
- [x] Remove legacy byte configuration fields after all canonical configs, examples, fixtures, diagnostics, and release descriptions use MB.
- [x] Strict configuration rejects retired byte field names with an explicit unknown-field or migration error.
- [x] No canonical module imports retired scheduler modules or compatibility facades to implement core behaviour.
- [x] Plugin/controller names retained for user configuration resolve to policies rather than owning async execution.
- [x] Architecture/import tests prove there is only one engine loop and no Session scheduler module remains.
- [x] Generated configuration schema and current user documentation describe only the MB and Trial-level interfaces.
- [x] Focused tests, Ruff, compileall, lock verification, and `git diff --check` pass after deletion.

## Answer

Implemented through the single Trial-oriented `LoadEngine`, frozen scheduling policy, typed
commands, bounded runtime state, and canonical event/fact lifecycle. The five workload modes have
focused scheduling and engine coverage; no parallel production scheduler remains.
