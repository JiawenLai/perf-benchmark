# 06 — Command-driven request admission

**What to build:** Independent Logical Requests pass through a frozen AdmissionPolicy that returns typed Admit, Defer, or Reject commands, with real lifecycle transitions, deferred reconsideration, and Trial-boundary expiry.

**Blocked by:** 02 — Typed admission terminal facts.

**Status:** resolved

- [x] The built-in default is an explicit always-admit plugin visible in the ComponentGraph.
- [x] Policies receive immutable snapshots and cannot mutate scheduler queues or task maps.
- [x] Admit schedules an Attempt; Reject creates a terminal Logical Request with no Attempt; Defer is reconsidered at an absolute monotonic due time.
- [x] A request still deferred at the Trial boundary becomes Expired with a reason.
- [x] Offered, admitted, rejected, expired, Attempt, retry, and unmet Permit facts and metrics remain distinct.
- [x] Retry reuses request_id and creates a new attempt_id.
- [x] Focused LoadEngine/EventPublisher/lifecycle tests, Ruff, and compile checks pass.
