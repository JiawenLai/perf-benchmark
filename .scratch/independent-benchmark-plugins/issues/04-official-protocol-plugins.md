# 04 — Complete the official Protocol Plugin roster

**What to build:** every official wire API is a complete Protocol Plugin that owns endpoint,
authentication, headers, timeout, request encoding, response decoding, error classification, and
standard response events behind one Typed Host Contract.

**Blocked by:** 01 — Execute one independent Plugin Run end to end.

**Status:** ready-for-agent

- [ ] Every official Protocol identity owns a strict schema, manifest, executable factory, registration, and declared capabilities.
- [ ] Protocol middleware, response observers, and protocol diagnostics are private components rather than separately activated public Plugins.
- [ ] Streaming, non-streaming, text, vector, rerank, audio, and multimodal capabilities preserve their existing wire behavior.
- [ ] Static capability mismatches fail before target I/O and record-specific encoding failures remain at the Protocol boundary.
- [ ] Standard immutable response events retain Chassis-owned timing and terminal meanings.
- [ ] Each Protocol completes an applicable deterministic local contract Run and records its identity in provenance.
- [ ] Per-Protocol request, decode, error, capability, and secret-redaction conformance tests pass.
