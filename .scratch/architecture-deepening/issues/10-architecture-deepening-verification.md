# 10 — Verify and close the four deepening seams

**What to build:** Prove the four deepened module seams preserve external behavior and remove the duplicated implementation, private seam tests, and temporary pass-through layers.

**Blocked by:** 02 — Migrate Chat and Completions to shared SSE framing; 03 — Migrate Responses to shared SSE framing; 05 — Complete the Dataset Runtime Artifact acquisition slice; 07 — Deepen Prepared Dataset lifecycle for the Run path; 09 — Move allocation and scheduling fact append behind Run Provenance.

**Status:** claimed

- [x] Verify Chat, Completions, and Responses protocol behavior, including framing, terminal semantics, usage, errors, and offsets.
- [x] Verify Tokenizer and Dataset Runtime Artifact receipts, fallback, cache integrity, confinement, publication, cleanup, redaction, and bounded preparation memory.
- [x] Verify Prepared Dataset scope ownership, cache policy, read-only behavior, cleanup idempotence, and primary-error precedence across offline and Run paths.
- [x] Verify complete Run Provenance facts, canonical resume identity, allocation/scheduling append, persistence, reports, diagnostics, and redaction.
- [x] Verify canonical errors expose stable code/stage/retryable/fallback semantics without sensitive content.
- [ ] Delete remaining duplicated implementation, temporary compatibility facades, cache-layout/private-buffer/private-dict tests, and stale imports.
- [x] Run import-boundary architecture tests, memory tests, Ruff, compileall, git diff check, uv lock check, and the complete non-E2E suite.
- [ ] Confirm production AST/code size does not grow merely from abstraction and that no ADR or domain glossary constraint is violated.

## Answer

The protocol, Runtime Artifact, Prepared Dataset, provenance, and canonical-error behavior is covered by focused seam tests. The current non-E2E run produced 902 passed and 2 explicitly gated skips (large-data RSS and MySQL). Import boundaries, Ruff, compileall, `git diff --check`, and `uv lock --check` pass.

Two closure items remain intentionally visible: legacy tests still exercise the tuple preparation helper and cache-layout fixtures, and the existing AST size budget is already over baseline (`5184a95`: 13,033 lines versus a 12,950 limit; current implementation: 13,354; protocols: 960 versus 900). No gate was weakened to hide that debt.
