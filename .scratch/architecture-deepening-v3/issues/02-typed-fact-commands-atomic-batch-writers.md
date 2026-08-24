# 02 — Typed fact commands and atomic batch writers

**What to build:** Make event-to-fact conversion happen once at the Durable Fact Acceptance seam. Arrival, Logical Request/Attempt, and Session implementations consume typed, payload-free fact commands while preserving one atomic batch transaction and replayable WAL cleanup.

**Blocked by:** 01 — Fact Acceptance lifecycle ownership

**Status:** resolved

- [x] Supported Host Events are classified and redacted exactly once.
- [x] Arrival, Logical Request/Attempt, and Session writers do not parse complete Host Events independently.
- [x] Prompt, response, media, and credential payloads are absent from accepted WAL data and persisted diagnostics.
- [x] All fact families and corresponding WAL cleanup commit or roll back together.
- [x] A writer failure retains replayable WAL input and leaves no partial facts.
- [x] Existing Run/Trial, retry, Session, Permit, warmup, and metric fact semantics remain unchanged.
- [x] Writer tests use typed fact fixtures; public durability tests still cross the ingestion interface.

## Answer

Durable Fact Acceptance now classifies each payload-free Host Event once into typed arrival,
request, or Session commands. The SQLite implementation consumes those classified batches under the
existing single transaction and removes WAL rows only when every fact family commits. Existing
fact-ingestion, WAL, lifecycle, code-size, and complete non-E2E suites pass.
