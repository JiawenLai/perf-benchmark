# 03 — Propagate request-only upstream cancellation

**What to build:** cancelling one Attempt releases all request-owned resources and best-effort propagates the
client abandonment to the target without cancelling unrelated Attempts or destroying shared client state.

**Blocked by:** None — can start immediately.

**Status:** complete — commit `65e2d5f`; transport cancellation and isolation tests pass.

- [x] Cancelling one Attempt stops only its response execution and leaves concurrent Attempts running.
- [x] The response reader, observer, timer, and in-flight permit are released exactly once.
- [x] Streaming transports use a per-stream reset where supported; HTTP/1.1 closes or discards only the affected connection when reuse is unsafe.
- [x] The shared client/session and unaffected connection-pool capacity remain usable after cancellation.
- [x] Propagation reports a stable mode such as stream reset, connection close, or local-only, plus a redacted diagnostic on failure.
- [x] Propagation failure does not change the Attempt from cancelled into a service or client error.
- [x] Focused protocol client, concurrent isolation, cleanup, and resource-leak tests pass.
