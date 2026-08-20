# 05 — Retry cancelled Logical Requests consistently

**What to build:** response-policy cancellation enters one Logical Request-level Request Retry contract shared
by independent requests and Session Turn requests, with a fresh Attempt and fresh thresholds on each retry.

**Blocked by:** 04 — Execute chunk and time cancellation in LoadEngine.

**Status:** complete — commits `e84933d`, `f489680`, `ea2806c`; retry contract tests pass.

- [x] Request Retry preserves Logical Request identity and assigns a new Attempt identity.
- [x] Each retry resamples chunk/time thresholds from the retry Attempt's deterministic keyed streams.
- [x] Independent requests and Session Turns use the same retry eligibility, maximum, and backoff contract.
- [x] Cancellation retries only when Request Retry configuration allows `response-stream-policy`; otherwise the Logical Request terminates cancelled.
- [x] Exhausted retries produce one terminal Logical Request outcome while retaining every Attempt outcome in lifecycle order.
- [x] Session context does not absorb partial output from cancelled Attempts, and the existing terminal Session policy applies after retry exhaustion.
- [x] The public `retry-turn` configuration and terminology are deleted without aliases or compatibility fallback.
- [x] Focused independent, Session, retry-success, retry-exhaustion, identity, and result-count tests pass.
