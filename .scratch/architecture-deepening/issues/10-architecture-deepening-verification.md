# 10 — Verify and close the four deepening seams

**What to build:** Prove the four deepened module seams preserve external behavior and remove the duplicated implementation, private seam tests, and temporary pass-through layers.

**Blocked by:** 02 — Migrate Chat and Completions to shared SSE framing; 03 — Migrate Responses to shared SSE framing; 05 — Complete the Dataset Runtime Artifact acquisition slice; 07 — Deepen Prepared Dataset lifecycle for the Run path; 09 — Move allocation and scheduling fact append behind Run Provenance.

**Status:** resolved

- [x] Verify Chat, Completions, and Responses protocol behavior, including framing, terminal semantics, usage, errors, and offsets.
- [x] Verify Tokenizer and Dataset Runtime Artifact receipts, fallback, cache integrity, confinement, publication, cleanup, redaction, and bounded preparation memory.
- [x] Verify Prepared Dataset scope ownership, cache policy, read-only behavior, cleanup idempotence, and primary-error precedence across offline and Run paths.
- [x] Verify complete Run Provenance facts, canonical resume identity, allocation/scheduling append, persistence, reports, diagnostics, and redaction.
- [x] Verify canonical errors expose stable code/stage/retryable/fallback semantics without sensitive content.
- [x] Delete remaining duplicated implementation, temporary compatibility facades, cache-layout/private-buffer/private-dict tests, and stale imports.
- [x] Run import-boundary architecture tests, memory tests, Ruff, compileall, git diff check, uv lock check, and the complete non-E2E suite.
- [x] Confirm production AST/code size does not grow merely from abstraction and that no ADR or domain glossary constraint is violated.

## Answer

The protocol, Runtime Artifact, Prepared Dataset, provenance, and canonical-error behavior is covered by focused seam tests. The complete non-E2E run produced 902 passed and 2 explicitly gated skips (large-data RSS and MySQL). The final shared worktree also passes 211 focused architecture, resource, adapter, controller, and protocol tests, Ruff, compileall, `git diff --check`, and `uv lock --check`.

The tuple preparation helper and retired compatibility facades are deleted. Callers and tests use `PreparedDatasetScope`, and import-boundary tests prevent the retired seams from returning. Runtime Artifact tests now exercise public receipts and prepared manifest facts instead of cache-layout files, private downloader registries, private revision resolvers, or private stream buffers.

The production AST gates pass without raising their limits: total `12,932/12,950`, non-command production `11,948/11,950`, command adapters `984/1,005`, core/engine/application `4,962/5,050`, protocols `887/900`, and datasets `2,559/2,900`. ADR and domain-glossary architecture checks pass.
