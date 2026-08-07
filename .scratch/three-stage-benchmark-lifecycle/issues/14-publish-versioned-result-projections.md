# 14 — Publish versioned Result Projections

**What to build:** Expand the canonical result model with auditable Projection Executions and immutable Result Projections for new result stores, without mutating existing result databases in place.

**Blocked by:** 01 — Persist stage outcomes and Preparation Executions.

**Status:** resolved

- [x] Projection Execution records every attempt with frozen facts, projection contract, and formula identities plus sanitized status and diagnostics.
- [x] A Result Projection becomes visible only through successful atomic publication.
- [x] Repeating the same facts, contract, and formula identity returns the same immutable projection idempotently.
- [x] Different formula or contract versions create coexisting projections and never overwrite historical results.
- [x] Formal projection requires complete persisted facts; incomplete Runs can produce only explicitly diagnostic projections.
- [x] Online Observation types are rejected by formal projection entry points.
- [x] The new canonical schema has an explicit version and rejects incompatible nonempty stores before modification.

## Answer

Added `result-projection-v1` immutable SQLite artifacts and a separate Projection Execution journal.
Projection identities hash complete persisted facts, scope, contract, formula, and diagnostic mode;
publication is atomic and idempotent, while version changes coexist. Formal entry points accept only
`PersistedRunFactsRef`, reject online observations, and require complete facts unless diagnostic mode is
explicit.
