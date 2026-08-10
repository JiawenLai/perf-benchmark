# 18 — Localize Selected Media and Isolate the Runtime Feed

**What to build:** Materialize media only for selected candidates and make Load Execution consume a bounded, read-only feed over the Prepared Workload alone.

**Blocked by:** 15 — Freeze Fixed Trial Allocation Before Materialization.

**Status:** resolved

- [x] Prepared Dataset stores Media Locators and never downloads unselected media.
- [x] Prepared Workload localization applies effective Dataset/Protocol item, aggregate, kind, placement, and cardinality limits.
- [x] Selected media becomes immutable local Media References owned by the Run-scoped Prepared Workload.
- [x] Media incompatibility or resource failure terminates Preparation before Logical Request or Attempt creation.
- [x] Workload Feed opens only Prepared Workload plus Feed Plan rank ranges and validates all artifact identities.
- [x] Runtime performs no source read, normalization, Selection query, media download, media conversion, or tokenizer discovery.
- [x] Feed count/byte prefetch, starvation, cleanup, and selected-only media tests remain bounded for independent and Session workloads.

**Answer:** Selected media is localized during run-scoped Prepared Workload materialization with effective dataset/protocol limits and immutable dependency identities. Runtime Feed accepts only Prepared Workload plus rank ranges, validates artifact dependencies, and reads bounded local payloads without reopening Selection or source records. Preparation rejects unsupported or oversized media before execution artifacts are created.

**Verification:** `uv run ruff check` on all Ticket 18 files; focused regression suite `51 passed`; `uv run pytest -q --ignore=tests/e2e` previously reached `1100 passed, 1 skipped, 4 failed`, with the four failures confined to known Ticket 13/cache lifecycle and client timing issues outside this ticket; `git diff --check` passed.
