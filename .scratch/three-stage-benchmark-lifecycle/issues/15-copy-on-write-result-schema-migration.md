# 15 — Add copy-on-write result schema migration

**What to build:** Preserve existing canonical result databases through the accepted copy-on-write migration policy while keeping schema migration separate from metric reprojection.

**Blocked by:** 14 — Publish versioned Result Projections.

**Status:** ready-for-agent

- [ ] Migration copies a supported previous canonical result store into a new target-schema store without modifying the source.
- [ ] Raw fact tables are verified using declared row counts and content hashes before publication.
- [ ] The migrated store is published atomically only after complete structural and fact verification.
- [ ] Migration does not invent successful Result Projection identities or silently reproject historical facts.
- [ ] Unsupported or structurally mismatched sources fail with an actionable error before destination publication.
- [ ] Failure leaves the source usable and removes or quarantines the incomplete destination.
