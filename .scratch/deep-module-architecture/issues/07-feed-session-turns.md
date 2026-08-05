# 07 — Feed Session Turns and contract raw cursor ownership

**What to build:** Extend the Prepared workload feed to Session references and on-demand Turns, migrate Session and first-turn-warmup consumers, and remove raw cursor ownership and synchronous runtime fallbacks from application and engine paths.

**Blocked by:** 06 — Feed frozen Independent Selections asynchronously.

Status: resolved

- [x] Fixed active Sessions, Session request rate, and first-turn warmup consume Session references and Turns through the async feed contract.
- [x] Turn lookup preserves prepared conversation identity, ordinal order, historical timestamps, and context inputs.
- [x] Session rank window, cycling, exhaustion, count/MB bounds, and oversize behaviour remain equivalent.
- [x] Application orchestration no longer creates, retains, or closes a raw workload cursor.
- [x] LoadEngine consumes only the async feed interface and retains only a lightweight defensive invariant against adapter bound violations.
- [x] Runtime synchronous cursor fallback and duplicate normal-bound enforcement are removed.
- [x] Success, first-turn warmup, engine failure, cancellation, and cleanup tests prove all SQLite and thread-owned resources close exactly once in effect.
- [x] Prepared and Selection schemas, cache identity, manifest, and workload ordering remain unchanged.

## Answer

Implemented in the canonical runtime-state, scheduling, workload-feed, fact-ingestion,
projection, and Trial phase modules. Focused contract and architecture tests cover the ticket;
blocking prepared-data access stays behind the async feed thread boundary.
