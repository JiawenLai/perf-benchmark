# 07 — Run fixed active Sessions through the unified Trial loop

**What to build:** Make successful fixed-active-Session workloads execute end to end through the
unified loop, including Session activation, serial Turns, context construction, think-time timers,
replacement, terminal facts, and bounded active state.

**Blocked by:** 04 — Harden the independent-request lifecycle in the unified loop.

Status: resolved

- [x] The engine activates no more than the configured number of Sessions and never runs two Turns from one Session concurrently.
- [x] SessionStarted, SessionReady, SessionThinking, Request, Attempt, SessionCompleted, and queue facts follow one deterministic order.
- [x] Recorded-context and append-actual-output policies preserve their existing successful-input semantics through a private context adapter.
- [x] Think-time expiry makes the next Turn ready through a stable timer reference and does not create a Permit.
- [x] Completed Sessions release their active, ready, thinking, task, context, and runtime references before replacements are activated.
- [x] Ready, thinking, and in-flight collections contain stable references to active Sessions rather than duplicated Session state.
- [x] Active Session, in-flight Attempt, buffered input, and context MB high-water marks remain within configured limits.
- [x] Public-seam tests cover multiple Sessions, multiple Turns, replacement, zero/fixed/recorded think time, both context policies, and same-due timers.
- [x] The successful fixed-active-Session path no longer enters a controller-owned async runner.

## Answer

Implemented through the single Trial-oriented `LoadEngine`, frozen scheduling policy, typed
commands, bounded runtime state, and canonical event/fact lifecycle. The five workload modes have
focused scheduling and engine coverage; no parallel production scheduler remains.
