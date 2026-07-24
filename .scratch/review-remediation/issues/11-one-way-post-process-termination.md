# 11 — Enforce one-way Post-process termination

**What to build:** Each Post-process Execution appends once and can make exactly one transition from
running to completed or failed, preserving already-terminal export and sync facts when later work fails.

**Blocked by:** None — can start immediately.

**Status:** resolved

- [x] Finalization succeeds only for an existing running execution and rejects attempts to rewrite a
  completed or failed fact.
- [x] A multi-run comparison export failure marks only executions that are still running as failed.
- [x] A failure after one comparison execution completes cannot change that completed execution.
- [x] Repeated export and sync invocations continue to append distinct execution identities.
- [x] Public result-store and export tests cover partial completion, later failure, and repeated
  finalization.
- [x] Focused tests, Ruff, compile checks, and diff checks pass.

## Resolution

Post-process finalization now requires an existing running execution and updates with a running-state
guard. Export compensation leaves already-completed comparison executions unchanged and fails only the
executions that remain running, including executions created before a later comparison setup failure.
Remote sync terminates a failed delivery before updating its outbox attempt, so persistence errors cannot
strand or duplicate the execution fact.
