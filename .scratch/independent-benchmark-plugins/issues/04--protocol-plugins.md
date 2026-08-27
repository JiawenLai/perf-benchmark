# 04 — Complete the Protocol Plugin roster

**What to build:** every installed wire API is a complete Protocol Plugin that owns endpoint,
authentication, headers, timeout, request encoding, response decoding, error classification, and
standard response events behind one Typed Host Contract.

**Blocked by:** 01 — Execute one independent Plugin Run end to end.

**Status:** done

- [x] Every Protocol identity owns a strict schema, manifest, executable factory, registration, and declared capabilities.
- [x] Protocol middleware, response observers, and protocol diagnostics are private components rather than separately activated public Plugins.
- [x] Streaming, non-streaming, text, vector, rerank, audio, and multimodal capabilities preserve their existing wire behavior.
- [x] Static capability mismatches fail before target I/O and record-specific encoding failures remain at the Protocol boundary.
- [x] Standard immutable response events retain Chassis-owned timing and terminal meanings.
- [x] Each Protocol completes an applicable deterministic local contract Run and records its identity in provenance.
- [x] Per-Protocol request, decode, error, capability, and secret-redaction conformance tests pass.

**Evidence:** `tests/test_protocol_plugins.py`, `tests/test_protocol_plugin_local_runs.py`,
`tests/test_protocol_request_assembly.py`, `tests/test_chat_variants.py`,
`tests/test_vector_application.py`, `tests/test_audio_protocol.py`,
`tests/test_completions_protocol.py`, `tests/test_responses_protocol.py`,
`tests/test_protocol_capability_contract.py`.
