# 07 — Migrate Session and Production Trace Profiles

**What to build:** Move conversation-oriented sources and production traces onto the frozen Arrow Profile Route while preserving Session, Turn, security, and replay facts.

**Blocked by:** 04 — Complete the OpenAI Messages Profile Route; 05 — Harden Profile Lifecycle and Failure Boundaries.

**Status:** resolved

- [x] Conversation Profiles preserve explicit conversation identity, coherent User Key, stable Turn order, and complete Session membership.
- [x] Missing identities, timestamps, or ordinals required by the selected Conversation Partition Policy fail Preparation.
- [x] Generated Session membership is not repartitioned by source policies.
- [x] Production Trace preserves only allowlisted canonical controls and sanitized identity facts.
- [x] Credentials, forbidden headers, raw trace envelopes, prompts, and responses do not enter diagnostics or result facts.
- [x] Independent and Session end-to-end tests reopen complete Prepared Dataset candidates without importing source schemas downstream.

## Answer

Migrated conversation-oriented Profiles and `production-trace` onto the frozen Arrow Profile Route.
Conversation normalization now requires an explicit `id`, carries one coherent optional `user_key` and
source `created` timestamp to every canonical Turn, emits deterministic ordinals, and rejects malformed
Loogle pairs instead of silently reducing the population. Prepared Session candidates reopen from complete
canonical records and retain no source schema.

Production Trace now requires explicit `request_id`, `timestamp`, and object-valued `request_body` fields.
It preserves only protocol-independent messages, requested output limit, model override, scalar allowlisted
controls, and HMAC header digests. Reserved, credential-like, malformed, or non-allowlisted body/header
fields fail preparation; prompts, response envelopes, header values, credentials, and HMAC keys are absent
from persisted diagnostics and facts. The normalizers remain in the existing built-in Profile catalog and
reuse its canonical parsing helpers without adding a parallel Profile module or increasing code-size budgets.

Verification:

- focused session/trace/profile/preparation suite: `43 passed`
- `uv run pytest -q --ignore=tests/e2e`: `1067 passed, 1 skipped`
- `uv lock --check`: passed
- `uv run ruff check perf_benchmark tests`: passed
- `uv run python -m compileall -q perf_benchmark`: passed
- `git diff --check`: passed
- skipped large-data gate remains opt-in via `PERF_RUN_LARGE_DATA_TESTS=1`
