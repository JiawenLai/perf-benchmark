# 03 — Migrate Responses to shared SSE framing

**What to build:** Make Responses use the shared SSEFrame interface while preserving Responses-specific output, usage, failure, incomplete, and completion semantics.

**Blocked by:** 02 — Migrate Chat and Completions to shared SSE framing.

**Status:** resolved

- [x] Route Responses streaming chunks through the shared framing implementation.
- [x] Preserve response.output_text.delta, response.reasoning_text.delta, function-call argument events, usage, response.completed, response.failed, and response.incomplete behavior.
- [x] Preserve non-stream Responses decoding and completion behavior.
- [x] Preserve received offsets and incomplete-stream error behavior through the canonical errors contract.
- [x] Remove Responses-specific byte buffer and framing implementation.
- [x] Add adapter-level and cross-protocol framing regression tests; verify all three protocol adapters share one framing implementation.

## Answer

Responses streaming now consumes the shared immutable frame seam, including event-name fallback,
fragmented UTF-8, reasoning, tool arguments, usage, failure/incomplete terminals, completion, offsets,
and typed incomplete-frame causes. Non-stream behavior remains adapter-owned. Cross-protocol focused
tests, Ruff, compileall, and diff checks pass.
