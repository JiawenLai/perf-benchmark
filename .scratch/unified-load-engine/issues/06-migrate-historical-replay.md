# 06 — Migrate historical replay to the unified Trial loop

**What to build:** Replay independent requests through the unified loop using prepared historical
timestamps as one deterministic absolute schedule, preserving scale, ordering, lag facts, and bounded
execution.

**Blocked by:** 05 — Migrate request rate to the unified Trial loop.

Status: resolved

- [x] Historical due times are relative to the first eligible record and scaled by the configured time scale.
- [x] Replay uses absolute monotonic due offsets and does not accumulate scheduler delay into later requests.
- [x] Equal or adjacent historical times use stable prepared order and the common deterministic tick contract.
- [x] Missing, invalid, or decreasing required timestamps fail explicitly before producing misleading dispatch facts.
- [x] Historical replay respects in-flight, input-buffer, MB, duration, drain, and cancellation bounds from the unified loop.
- [x] Client lag samples and persisted Logical Request/Attempt facts retain their established semantics.
- [x] Public-seam tests cover scale, stable ordering, lag, invalid history, duration, and same-tick completion/due-time collisions.
- [x] The legacy historical-replay scheduler is no longer used by migrated tests or canonical composition adapters.

## Answer

Implemented through the single Trial-oriented `LoadEngine`, frozen scheduling policy, typed
commands, bounded runtime state, and canonical event/fact lifecycle. The five workload modes have
focused scheduling and engine coverage; no parallel production scheduler remains.
