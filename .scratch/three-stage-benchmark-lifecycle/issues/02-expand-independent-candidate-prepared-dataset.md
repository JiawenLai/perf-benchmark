# 02 — Expand the Independent Candidate Prepared Dataset

**What to build:** Prepare an independent-request dataset into a versioned, Selection-independent candidate universe while preserving the existing runnable path during migration.

**Blocked by:** 01 — Persist stage outcomes and Preparation Executions.

**Status:** ready-for-agent

- [ ] The complete Dataset Selection Scope is loaded, normalized, and validated before Selection.
- [ ] Prepared Dataset stores complete Canonical Workload Records plus stable independent Workload Candidate identities and record membership.
- [ ] An invalid record outside the ranks a later policy would choose still fails preparation.
- [ ] Later candidate inspection and materialization can run without reopening or reinterpreting the raw source.
- [ ] The new prepared schema is versioned, bounded or disk-backed, and can coexist temporarily with the current production representation while callers migrate.
