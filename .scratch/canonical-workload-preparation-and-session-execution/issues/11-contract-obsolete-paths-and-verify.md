# 11 — Remove obsolete paths and verify the complete lifecycle

**What to build:** Present operators and maintainers with one authoritative preparation and Session execution architecture by deleting the superseded stores, identities, inference rules, scheduler branches, configuration, and documentation, then qualifying the complete flow for correctness and bounded resources.

**Blocked by:** 01 — Establish the unified Execution Sequence and Workload View contract; 02 — Publish a columnar Prepared Dataset and Population Count Ledger; 03 — Select before materialization and freeze Trial Allocation; 04 — Publish a unified Prepared Workload and bounded Feed; 05 — Prepare ShareGPT, LooGLE, and SWE Workload Views; 06 — Execute recorded-snapshot and live-text Context modes; 07 — Maintain the Active Session Window and exhaustion lifecycle; 08 — Unify Ready Session Selection and reselection; 09 — Build the on-demand Candidate Token Index; 10 — Persist Result Facts and preparation provenance

**Status:** ready-for-agent

- [ ] All preparation SQLite stores, journals, indexes, staging databases, candidate stores, Selection artifacts, Selection artifact fields, and their last callers are deleted.
- [ ] UserIdleGap/User-Key Session inference, separate request/session scheduler behavior, `session_sample_rate`, retired artifact layouts, and compatibility aliases/fallbacks are deleted without migration layers.
- [ ] Preparation and runtime package boundaries enforce that SQLite belongs only to Result Facts and Load Execution reads only a frozen Prepared Workload through Workload Feed.
- [ ] Public CLI/TOML, generated examples, Docker/Helm values where applicable, architecture/configuration/dataset/operations documentation, and diagnostics use the confirmed domain vocabulary and behavior.
- [ ] Internal ADR and agent material remains under `.agents/`; public `docs/` neither contains nor links internal grilling/ADR assets.
- [ ] ShareGPT, LooGLE, SWE, independent-request, recorded-snapshot, live-text, active-window, ready-selection, token Selection, retry, error-policy, and exhaustion integration suites pass.
- [ ] Large source scans, normalization rejections, Selection, token indexing, Prepared Workload publication, and runtime Feed demonstrate bounded memory and deterministic cleanup on success, failure, and cancellation.
- [ ] Identical input, effective configuration, Global Seed, resource identities, and dependency versions produce identical Projection, Selection, Allocation, random scheduling, and artifact identities.
- [ ] Repository lint, compile, lock verification, focused tests, non-network test suite, import-boundary checks, release-document checks, and `git diff --check` pass with no obsolete implementation references.
