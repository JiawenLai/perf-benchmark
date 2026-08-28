---
status: accepted
---

# Unify retry at the Logical Request level

Retry applies to a Logical Request rather than only to a Session Turn: independent requests and Session Turn
requests both retain their request identity and create a new Attempt. The old `retry-turn` configuration and
terminology are removed without a compatibility layer because cancellation and other Attempt outcomes need one
consistent retry contract across every workload mode; every retry independently resamples Attempt-scoped
stochastic policies such as response cancellation thresholds.

This ADR was previously filed as a duplicate `0080` number, then briefly as a colliding `0084` before
Dataset source-binding ADR-0084 claimed that number. Packaging-only ADR-0080 and Dataset source-binding
ADR-0084 retain those
numbers. It supersedes `retry-turn` language in ADR-0065, ADR-0076, and CONTEXT Preferred Ready Session wording.
