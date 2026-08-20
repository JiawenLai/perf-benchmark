# 02 — Validate cancellation and Output Chunk capabilities

**What to build:** Workload Activations can declare strict chunk/time response cancellation, while Protocol
capabilities and preflight reject combinations that cannot produce the promised request-level behavior.

**Blocked by:** 01 — Unify the bounded Distribution contract.

**Status:** complete — commit `0aee1bb`; focused configuration, protocol, and preflight tests pass.

- [x] Cancellation has no mode, enabled, or probability switch; omission disables it and an empty object fails validation.
- [x] Chunk and time independently accept the canonical Distribution contract and at least one is required.
- [x] Protocol-decoded non-empty TextDelta and ToolCallDelta events are standard Output Chunks; control, usage, metadata, role, and empty events are excluded.
- [x] Non-streaming chunk cancellation fails preflight while non-streaming time cancellation is accepted.
- [x] A streaming protocol without standard Output Chunk capability rejects chunk cancellation without fallback to raw frames or first-output events.
- [x] The normalized cancellation policy is owned by the Workload Activation and available to Trial execution.
- [x] Focused configuration, protocol decoding, capability, and preflight tests pass.
