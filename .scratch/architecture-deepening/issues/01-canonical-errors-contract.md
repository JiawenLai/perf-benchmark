# 01 — Establish the canonical errors contract

**What to build:** Establish the stable error interface used by the four architecture seams, so callers and tests can handle failure semantics without parsing human-readable strings.

**Blocked by:** None — can start immediately.

**Status:** resolved

- [x] Define the canonical error contract with stable code, stage, retryable, fallback, redacted context, and cause chaining.
- [x] Define the minimal classifications needed by Runtime Artifact acquisition, Prepared Dataset lifecycle, Run Provenance, and SSE framing.
- [x] Define structured aggregation for multiple Runtime Artifact attempts without exposing secrets or third-party exception bodies.
- [x] Preserve compatibility for existing named errors such as protocol, dataset-read, storage-limit, and persistence errors.
- [x] Add contract tests asserting machine-readable error facts and redaction; do not migrate unrelated repository-wide ValueError/RuntimeError sites.
- [x] Pass focused tests, Ruff, compileall, and diff checks.

## Answer

Canonical errors now expose immutable, recursively redacted machine facts and explicit cause chains.
Dataset read, prepared storage limit, protocol decode, and result persistence names retain their legacy
base classes while participating in the canonical classification. Ordered Runtime Artifact attempts
carry only structured, redacted facts. Focused tests, Ruff, and compileall pass.
