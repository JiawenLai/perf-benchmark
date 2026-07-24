# 02 — Typed admission terminal facts

**What to build:** Rejected and Expired Logical Requests use one closed domain type and retain their terminal reason without ever creating an Attempt or being counted as an HTTP failure.

**Blocked by:** 01 — Canonical fresh result schema.

**Status:** resolved

- [x] Admission terminal events cannot be constructed or consumed with an arbitrary outcome string.
- [x] Reducer and persistence use the same typed outcome and produce consistent rejected/expired counts.
- [x] Rejected and expired Logical Request facts persist a terminal reason and zero Attempts.
- [x] Retry identity and existing Logical Request headline metrics remain unchanged.
- [x] Focused lifecycle/result-store tests, Ruff, and compile checks pass.

## Resolution

Admission terminal facts now use the closed `AdmissionTerminalOutcome` domain enum. Invalid strings fail
at event construction, before any subscriber can mutate online metrics. Rejected and Expired Logical
Requests persist their terminal reason and retain zero Attempts. The complete result-store, console, and
diagnostics slice passed (32 tests), together with Ruff and compileall.
