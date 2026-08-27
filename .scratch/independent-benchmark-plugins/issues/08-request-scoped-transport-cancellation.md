# 08 — Cancel one Attempt from Transport Runtime handoff

**What to build:** the Chassis measures a cancellation time threshold from Transport Runtime handoff
and propagates cancellation only to the addressed Attempt while preserving concurrent requests,
connection-pool usability, partial response facts, and terminal ordering.

**Blocked by:** 07 — Validate unified cancellation distributions and capabilities.

**Status:** done

- [x] The time clock starts after active-request registration and immediately before request send, excluding preparation, encoding, and task scheduling.
- [x] Chunk cancellation records the Nth valid Output Chunk and stops awaiting later chunks.
- [x] The first reached chunk/time threshold wins, while an already observed same-time completion wins over cancellation.
- [x] Cancellation never rewrites a completed, failed, or timed-out Attempt.
- [x] Request-addressed cancellation is idempotent and leaves unrelated concurrent Attempts running.
- [x] Stream reset, connection close, local-only cancellation, pre-header cancellation, and propagation failure retain a cancelled policy outcome with redacted diagnostics.
- [x] Shared sessions and connection pools remain usable after cancellation.
- [x] Streaming and non-streaming local Runs prove cancellation through the canonical LoadEngine and Transport Runtime seams.

**Evidence:** `tests/test_unified_load_engine.py` (time handoff, chunk thresholds, completion-vs-cancel
races, propagation rejection/redaction), `tests/test_openai_chat_client.py` (request-scoped cancel,
pool reuse, pre-header/local-only, redacted propagation failure), plus Definition-path non-stream
time cancel in `tests/test_cancel_definition_qualification.py`.
