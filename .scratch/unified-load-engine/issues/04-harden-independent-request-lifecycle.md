# 04 — Harden the independent-request lifecycle in the unified loop

**What to build:** Complete the independent-request scheduler contract so fixed-concurrency Trials
handle admission, completion priority, duration, drain, cancellation, exhaustion, and invalid policy
commands entirely inside the unified loop.

**Blocked by:** 03 — Run a fixed-concurrency tracer through the unified Trial loop.

Status: resolved

- [x] Admit, Defer, Reject, and Deferred-to-Expired transitions produce the established Logical Request facts and counts.
- [x] A rejected Logical Request starts no Attempt, while a deferred request retains one identity until admitted or expired.
- [x] Deferred/pending requests and buffered input share the configured unit bound and cannot grow with Trial duration.
- [x] Multiple same-tick completions resolve by dispatch sequence before timer or input candidates can dispatch new work.
- [x] Cursor exhaustion and finite cycling terminate according to workload policy without policy-level `WAIT` or `STOP` commands.
- [x] Once duration is observed, no new independent Attempt starts; only boundary-before in-flight Attempts drain.
- [x] Successful drain, drain timeout, external cancellation, and critical event-delivery failure all release tasks and emit one terminal fact per Logical Request.
- [x] Stale generation, ineligible candidates, incompatible causes, unknown commands, and limit violations publish a body-free invariant failure and use common cleanup.
- [x] Fixed-concurrency lifecycle tests cover happy path and all listed terminal paths through `run_trial(...)`.

## Answer

Implemented through the single Trial-oriented `LoadEngine`, frozen scheduling policy, typed
commands, bounded runtime state, and canonical event/fact lifecycle. The five workload modes have
focused scheduling and engine coverage; no parallel production scheduler remains.
