# 02 — Complete Dataset and Selection Plugins

**What to build:** every Dataset and the complete Selection capability use the independent
Plugin contract from ticket 01 and can prepare, select, allocate, execute, and audit a deterministic
Run without exposing private loader, profile, ordering, or quota components as public Plugins.

**Blocked by:** 01 — Execute one independent Plugin Run end to end.

**Status:** ready-for-agent

- [x] JSONL, ShareGPT, and OpenAI Messages Dataset identities each own a strict schema, manifest, factory, registration, and lifecycle. (JSONL removed; `openai-messages-dataset` + Loader plugins replace it.)
- [x] Dataset factories produce the canonical bounded Dataset contract with explicit Profile validation and rejection diagnostics.
- [x] The Selection Plugin owns eligibility, ordering, quota, and randomness while preserving complete Execution Sequence atomicity.
- [x] Dataset and Selection defaults are normalized once and appear in secret-free Run provenance.
- [x] Local and provider-backed resource identities, generation, tokenizer requirements, and memory bounds retain existing behavior.
- [x] Per-Plugin conformance tests prove preparation, selection, allocation, reproducibility, and no-I/O configuration failure.
- [ ] Each Dataset can complete a canonical local Run with the Selection Plugin and the ticket-01 Workload/Protocol pair. (proven for openai-messages, sharegpt, gsm8k; remaining roster still open)
