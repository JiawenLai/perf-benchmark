# 15 - Close Attempt Failure, Cancellation, and Cleanup Contract

**What to build:** Complete the Attempt lifecycle contract for sink failures, observer/client errors,
drain timeout, external cancellation, redaction, terminal uniqueness, and reference release.

**Blocked by:** 14 - Migrate Independent and Session Attempt Paths.

Status: resolved

- [x] Independent and Session cover symmetric scheduled/started/response/terminal failure matrices.
- [x] Each in-flight Attempt receives one terminal fact under failure, timeout, and cancellation.
- [x] Completed facts survive unrelated sink failures and late cleanup.
- [x] Error facts redact prompt, response, secret, and request-body content.
- [x] Attempt task, observer, runtime, and Session references return to zero after terminal cleanup.

## Answer

Failure, timeout, sink error and cancellation paths preserve terminal facts and redact diagnostics.
External cancellation now explicitly cancels response-observer work before Attempt cleanup completes.
