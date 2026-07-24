# 10 — Preserve one Logical Request across retries

**What to build:** A Logical Request remains non-terminal while its error policy permits another
Attempt, and reaches exactly one terminal outcome only after the final Attempt or an admission terminal
decision.

**Blocked by:** None — can start immediately.

**Status:** resolved

- [x] A failed Attempt is recorded without prematurely terminating the Logical Request when retry is
  selected.
- [x] Every retry reuses the Logical Request identity and receives a distinct Attempt identity.
- [x] A retry sequence publishes and persists one terminal Logical Request outcome and one terminal fact
  per Attempt in lifecycle order.
- [x] Rejected and expired Logical Requests still create no Attempt and retain their terminal reasons.
- [x] Offered, admitted, Attempt, retry, success, and HTTP failure counters remain semantically distinct.
- [x] Public LoadEngine and event/persistence tests cover failed-then-successful and exhausted-retry paths.
- [x] Focused tests, Ruff, compile checks, and diff checks pass.

## Resolution

Attempt terminal events now carry an explicit Logical Request terminal flag. Session error policy decides
retry before publication, so failed-then-successful and exhausted sequences persist every Attempt while
publishing exactly one Logical Request terminal outcome.
