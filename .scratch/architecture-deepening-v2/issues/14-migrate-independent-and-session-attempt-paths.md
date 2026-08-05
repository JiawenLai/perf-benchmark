# 14 - Migrate Independent and Session Attempt Paths

**What to build:** Route Independent Requests, Session Turns, retries, and boundary dispatch through
the same private Attempt lifecycle behavior while preserving Logical Request, Attempt, Session, and Turn facts.

**Blocked by:** 13 - Extract the Private Attempt Lifecycle.

Status: resolved

- [x] Independent and Session dispatch share per-Attempt spec and terminalization behavior.
- [x] Retry preserves Logical Request identity and creates a distinct Attempt identity.
- [x] Session Turn progression and Session lifecycle facts remain domain-specific.
- [x] ProtocolClient and response-observer adapters remain the existing real adapters at their seams.
- [x] Cross-Attempt event ordering remains owned by LoadEngine.

## Answer

Independent and Session dispatch share the private Attempt lifecycle while preserving Logical Request,
Attempt, Session, Turn, retry, adapter, and cross-Attempt scheduling contracts.
