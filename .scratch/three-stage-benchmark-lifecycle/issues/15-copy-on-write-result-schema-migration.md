# 15 — Add copy-on-write result schema migration

**What to build:** Preserve existing canonical result databases through the accepted copy-on-write migration policy while keeping schema migration separate from metric reprojection.

**Blocked by:** 14 — Publish versioned Result Projections.

**Status:** resolved

- [x] Migration copies a supported previous canonical result store into a new target-schema store without modifying the source.
- [x] Raw fact tables are verified using declared row counts and content hashes before publication.
- [x] The migrated store is published atomically only after complete structural and fact verification.
- [x] Migration does not invent successful Result Projection identities or silently reproject historical facts.
- [x] Unsupported or structurally mismatched sources fail with an actionable error before destination publication.
- [x] Failure leaves the source usable and removes or quarantines the incomplete destination.

## Answer

Added a copy-on-write `ResultStoreMigrator`. It validates the canonical source, backs it up to a private
staging store, compares row counts and streaming content hashes for every raw fact table, revalidates
the target structure, and only then atomically publishes. It never mutates the source or creates
projection identities; any mismatch removes staging and leaves source/destination authority unchanged.
