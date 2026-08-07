# 14 — Publish versioned Result Projections

**What to build:** Expand the canonical result model with auditable Projection Executions and immutable Result Projections for new result stores, without mutating existing result databases in place.

**Blocked by:** 01 — Persist stage outcomes and Preparation Executions.

**Status:** ready-for-agent

- [ ] Projection Execution records every attempt with frozen facts, projection contract, and formula identities plus sanitized status and diagnostics.
- [ ] A Result Projection becomes visible only through successful atomic publication.
- [ ] Repeating the same facts, contract, and formula identity returns the same immutable projection idempotently.
- [ ] Different formula or contract versions create coexisting projections and never overwrite historical results.
- [ ] Formal projection requires complete persisted facts; incomplete Runs can produce only explicitly diagnostic projections.
- [ ] Online Observation types are rejected by formal projection entry points.
- [ ] The new canonical schema has an explicit version and rejects incompatible nonempty stores before modification.
