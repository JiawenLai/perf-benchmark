# 08 — Enforce the Production Trace header safety boundary

**What to build:** Make the non-replayable Production Trace header policy explicit and enforceable. Sensitive, content-framing, and hop-by-hop headers are rejected even when configured in an allowlist; permitted identity evidence never retains or sends the captured value.

**Blocked by:** None — can start immediately.

Status: resolved

- [x] Authorization, Proxy-Authorization, Cookie, Set-Cookie, Content-Type, Content-Length, Connection, Keep-Alive, Proxy-Authenticate, TE, Trailer, Transfer-Encoding, and Upgrade are reserved case-insensitively and cannot enter the trace header allowlist.
- [x] A record containing any reserved header fails with header names and policy reason but never includes the captured value in the exception.
- [x] Non-sensitive allowlisted headers retain only normalized names and keyed digests needed for identity/audit; raw values are discarded during normalization.
- [x] Prepared workload data, selection facts, result facts, reports, logs, and failure diagnostics contain no captured header values.
- [x] Protocol requests never replay captured header values. Authentication and tenant headers come only from explicit target middleware/configuration, whose values remain redacted.
- [x] Existing body reserved-field, record-size, streaming JSONL, HMAC fingerprint, and target-precedence guarantees remain intact.
- [x] Tests use unique secret sentinels and search every prepared/result/log/error surface to prove absence.
- [x] Tests cover case variations, duplicate normalized names, each reserved header family, non-sensitive allowlisted headers, and target-configured headers.
- [x] Documentation explicitly identifies dynamic per-request headers, Parquet trace, and LoRA/endpoint route assignment as unsupported or deferred rather than complete.
- [x] The benchmark-gap analysis states that the bounded JSONL envelope is implemented while full captured-header replay is intentionally not supported.

## Answer

Implemented and verified through the canonical request lifecycle, frozen bindings, fresh-schema
SQLite, transactional projection, and append-only post-process execution seams. The final acceptance
evidence is summarized in this effort's `map.md`.
