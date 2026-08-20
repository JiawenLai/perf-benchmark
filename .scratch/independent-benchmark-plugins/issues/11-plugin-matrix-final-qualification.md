# 11 — Qualify the complete official Plugin matrix

**What to build:** one final qualification automatically enumerates every official Plugin and every
capability-compatible composition, rejects incompatible compositions before I/O, and proves the
combined Plugin, cancellation, retry, API-key, persistence, CLI, Web, and release contracts remain
coherent after legacy removal.

**Blocked by:** 06 — Make Benchmark Definition the sole composition authority; 09 — Unify cancellation retry, facts, and metrics; 10 — Select multiple API keys without persisting secrets.

**Status:** ready-for-agent

- [ ] The conformance harness discovers every official Dataset, Workload, Protocol, Selection, and Delivery identity and fails when any identity lacks required cases.
- [ ] Capability metadata automatically generates all legal official combinations rather than relying on a hand-picked list.
- [ ] Legal combinations compile, freeze deterministic provenance, and run through the highest applicable local seam.
- [ ] Incompatible modality, streaming, cancellation, cardinality, lifecycle, and criticality combinations fail before target I/O.
- [ ] Official and synthetic third-party Plugins pass the same Catalog, factory, Contract, provenance, and security conformance rules.
- [ ] Source and package checks prove no official runtime branch, nested official source layer, legacy public composition, compatibility alias, or fallback remains.
- [ ] User documentation, examples, CLI help, and Web catalog describe the same final Definition, cancellation, retry, and API-key contracts.
- [ ] All focused tests and the complete non-E2E suite pass, followed by Ruff, compileall, import boundaries, code-size gates, lock checks, documentation checks, and diff checks.
- [ ] Docker, external network, real target, model, and MySQL qualifications are reported separately when their environment is unavailable.
- [ ] A final code review finds no unresolved spec mismatch, merge regression, secret leak, lifecycle violation, or missing official Plugin coverage.
