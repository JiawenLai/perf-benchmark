# 12 — Verify the unified scheduling contract end to end

**What to build:** Prove the completed refactor preserves domain facts and workload semantics while
establishing the new deterministic ordering, policy identity, and bounded-memory contract across all
five modes, then align the architecture evidence for final review.

**Blocked by:** 11 — Remove legacy scheduler and byte interfaces.

Status: resolved

- [x] All five workload modes pass one complete happy-path contract scenario through the public Trial seam.
- [x] All five modes pass a deterministic same-tick collision scenario covering completion, timer/due time, and available input as applicable.
- [x] Independent and Session matrices cover admission outcomes, retry, duration, drain timeout, cancellation, exhaustion, warmup, and terminal facts as applicable.
- [x] Facts, ID relationships, counts, metrics, persisted results, duration, drain, and cancellation are semantically equivalent to the pre-refactor contract.
- [x] New traces follow dispatch-sequence completion priority and stable timer ordering without requiring event-for-event equality with legacy traces.
- [x] Policy hash, contract version, plugin identity, seed reproducibility, and per-Trial policy isolation are verified from persisted manifests.
- [x] Increasing-workload memory tests prove input/deferred state, active Sessions, timers/references, Attempt tasks, and context remain within count/MB ceilings.
- [x] Oversize and invariant failures remain explicit, body-free, and fully cleaned up.
- [x] Architecture, configuration, workload-mode, and acceptance documentation accurately describe the implemented canonical path.
- [x] `uv lock --check`, Ruff, compileall, the complete non-E2E test suite, and `git diff --check` pass; E2E requiring Docker/network remains unrun without explicit authorization.
- [x] The final working tree is ready for an independent Standards/Spec code review against the parent specification and ADR-0002.

## Answer

Implemented through the single Trial-oriented `LoadEngine`, frozen scheduling policy, typed
commands, bounded runtime state, and canonical event/fact lifecycle. The five workload modes have
focused scheduling and engine coverage; no parallel production scheduler remains.
