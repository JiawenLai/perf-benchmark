# 07 — End-to-end verification and alignment

**What to build:** The completed implementation is accurately documented and proven through local checks, real MySQL and Ollama integration, and a final Standards/Spec review.

**Blocked by:** 02 — Typed admission terminal facts; 03 — Terminal export executions; 04 — Durable remote-sync executions; 05 — Authoritative resolved dataset plan; 06 — Command-driven request admission.

**Status:** claimed

- [ ] Architecture, alignment, result-schema, plugin-extension, and operational documentation describe only implemented behaviour and state historical SQLite upgrades as unsupported.
- [ ] Lock verification, diff check, Ruff, compileall, focused tests, and the complete non-E2E suite pass.
- [ ] A real Docker MySQL test proves durable remote-only Post-process Execution history.
- [ ] A smoke benchmark against the existing local Ollama service proves an admitted Logical Request, one Attempt, successful protocol result, and persisted metrics.
- [ ] The large-data opt-in test remains explicitly reported rather than silently treated as covered.
- [ ] A final two-axis code review reports no unresolved Standards or Spec findings for this remediation.
