# 10 — Select multiple API keys without persisting secrets

**What to build:** a Protocol Plugin can use one or many runtime API keys with deterministic
Logical-Request assignment while every persisted Definition, Snapshot, hash, fact, provenance,
diagnostic, and report remains free of credential and header values.

**Blocked by:** 04 — Complete the Protocol Plugin roster; 06 — Make Benchmark Definition the sole composition authority; 09 — Unify cancellation retry, facts, and metrics.

**Status:** done

- [x] Single-key and multi-key environment variables are mutually exclusive and invalid empty, duplicate, or control-character values fail before preparation.
- [x] API-key values are accepted only from the runtime environment; configuration contains only strategy and optional weights.
- [x] Round-robin selection uses a stable Chassis-owned Logical Request ordinal and retries retain the same slot.
- [x] Random and weighted selection are deterministic from Global Seed and Logical Request identity without a shared mutable RNG.
- [x] A managed key overrides static Authorization; without a managed key, static authorization is preserved.
- [x] Request diagnostics expose only a non-secret slot identity and runtime errors redact every configured key.
- [x] Web persists a secret-free Definition envelope with header names only, passes values through the worker environment, and reinjects them before validation.
- [x] Run Snapshot, identity hashes, Plugin Set, provenance, facts, logs, reports, and historical Web state contain no header or key values.
- [x] Headless and Web integration tests cover selection, retry retention, precedence, worker injection, and secret absence.

**Evidence:** `tests/test_api_key_selection.py`, `tests/test_api_key_web_persistence.py`
(`_definition_envelope` + WebRunManager persistence / `PERF_RUN_EXTRA_HEADERS_JSON` injection),
`perf_benchmark/application/web_dashboard.py`, `perf_benchmark/cli/web_worker.py`,
`perf_benchmark/core/diagnostics.py::sanitize_persisted`.
