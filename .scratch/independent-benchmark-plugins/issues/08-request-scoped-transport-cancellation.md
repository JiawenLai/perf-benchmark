# 08 — Cancel one Attempt from Transport Runtime handoff

**What to build:** the Chassis measures a cancellation time threshold from Transport Runtime handoff
and propagates cancellation only to the addressed Attempt while preserving concurrent requests,
connection-pool usability, partial response facts, and terminal ordering.

**Blocked by:** 07 — Validate unified cancellation distributions and capabilities.

**Status:** ready-for-agent

- [ ] The time clock starts after active-request registration and immediately before request send, excluding preparation, encoding, and task scheduling.
- [ ] Chunk cancellation records the Nth valid Output Chunk and stops awaiting later chunks.
- [ ] The first reached chunk/time threshold wins, while an already observed same-time completion wins over cancellation.
- [ ] Cancellation never rewrites a completed, failed, or timed-out Attempt.
- [ ] Request-addressed cancellation is idempotent and leaves unrelated concurrent Attempts running.
- [ ] Stream reset, connection close, local-only cancellation, pre-header cancellation, and propagation failure retain a cancelled policy outcome with redacted diagnostics.
- [ ] Shared sessions and connection pools remain usable after cancellation.
- [ ] Streaming and non-streaming local Runs prove cancellation through the canonical LoadEngine and Transport Runtime seams.
