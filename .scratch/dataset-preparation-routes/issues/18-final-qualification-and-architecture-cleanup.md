# 18 - Final Qualification and Architecture Cleanup

**What to build:** Qualify the completed Dataset Preparation Route architecture across all supported source,
generation, Plugin, Protocol, cache, memory, and deterministic-concurrency behavior, then remove remaining
dead code and documentation drift.

**Blocked by:** 17 - Remove Legacy Dataset Pipeline and Add Migrations.

**Status:** ready-for-agent

- [ ] All four Routes pass end-to-end DatasetPreparer tests for independent and supported session workloads.
- [ ] External Loader and Profile Definition conformance tests pass with duplicate, invalid, ambiguous, and
      terminal failure cases.
- [ ] Exact OpenAI Messages mappings, optional tools/Historical Response, rejection facts, and no-fallback
      behavior pass regression tests.
- [ ] Protocol static and record-specific incompatibility tests prove no target I/O occurs before failure and
      no raw data is reopened.
- [ ] One-worker and multi-worker generation output is identical in content, facts, and order for every random
      Route; memory and in-flight batch bounds hold.
- [ ] Best-effort cache tests verify only configuration, locator, and seed key behavior and do not imply
      content or dependency validation.
- [ ] Import-boundary, Ruff, compile, focused, full non-E2E, CLI example, and diff checks pass.
- [ ] Dead imports, obsolete registries, generated descriptors, raw wrappers, stale tests, stale docs, and
      superseded terminology are removed without changing unrelated execution semantics.
- [ ] Generation throughput comparison is recorded as non-gating evidence, while correctness, bounded memory,
      deterministic output, rollback, and deadlock absence remain release gates.
