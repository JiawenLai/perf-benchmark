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

The protocol, Runtime Artifact, Prepared Dataset, provenance, and canonical-error behavior is covered by focused seam tests. The last complete shared-worktree non-E2E run produced 902 passed and 2 explicitly gated skips (large-data RSS and MySQL). The exact ticket commit passes its 36 focused lifecycle/import-boundary tests, Ruff, compileall, `git diff --check`, and `uv lock --check`; its complete non-E2E run is currently blocked during collection by the pre-existing `tests/test_health_diagnostics.py` import of the uncommitted `_runtime_memory_bounds` helper.

The tuple preparation helper is now deleted. Callers and tests use `PreparedDatasetScope`, and an import-boundary test prevents the private helper or compatibility facades from returning. One cache-layout fixture that read `.resource-manifest.json` was removed in favor of prepared manifest facts. Legacy tokenizer/HuggingFace tests still reach private adapter registries and cache paths, so the cache-layout/private-seam cleanup is not yet complete.

The production AST gate remains red in the ticket commit (`13,351` lines versus the `12,950` limit; protocols `960` versus `900`, measured by `tests/test_code_size_gates.py`). The ADR and glossary checks pass, but no gate was weakened to hide the size debt; the second closure item therefore remains open pending a real deletion/refactor that brings production back under the accepted baseline.
