# 02 — Migrate Chat and Completions to shared SSE framing

**What to build:** Make Chat and Completions decode fragmented streaming responses through one SSE framing interface while preserving their existing domain events and terminal semantics.

**Blocked by:** 01 — Establish the canonical errors contract.

**Status:** resolved

- [x] Establish an immutable SSEFrame seam carrying optional event name, raw data bytes, and received offset.
- [x] Centralize byte buffering, CRLF normalization, frame splitting, comment/event/data parsing, multiple data-line joining, and incomplete-frame detection.
- [x] Keep Chat and Completions JSON decoding, output mapping, usage mapping, [DONE], and event: done semantics in their protocol adapters.
- [x] Preserve all existing Chat and Completions response events, offsets, malformed-input behavior, and completion behavior.
- [x] Replace private framing tests with SSEFrame and adapter behavior tests.
- [x] Delete duplicated Chat/Completions framing implementation and verify protocol code size does not grow.

## Answer

Chat and Completions now consume immutable SSE frames from one bounded framer. The framer handles
fragmentation, comments, multi-line data, and every CR/LF/CRLF blank-line combination while adapters
retain JSON and terminal semantics. Adapter-visible decode errors and received offsets remain stable.
Focused protocol tests, Ruff, compileall, and diff checks pass.
