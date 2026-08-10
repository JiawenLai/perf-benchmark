# 05 - Provider Loader Resolution Chain

**What to build:** Extend the physical Loader contract with fixed Local, HuggingFace, and ModelScope
acquisition so an unresolved Dataset Resource Locator can use an existing SDK cache or download when absent,
without changing dataset semantics or adding a Provider Slot.

**Blocked by:** 04 - DatasetPreparer Source Route.

**Status:** ready-for-agent

- [ ] Automatic acquisition follows Local, HuggingFace, then ModelScope in that order with no configurable
      priority or score.
- [ ] Existing local resources win; explicit invalid local resources fail terminally.
- [ ] Provider not-found or unavailable advances to the next stage, while recognized acquisition, integrity,
      or read failures terminate preparation.
- [ ] HuggingFace and ModelScope SDK implementations preserve native physical artifacts and emit bounded
      Arrow batches through the same Loader Interface.
- [ ] Provider cache metadata may validate downloaded bytes with provider revision and integrity facts but is
      not used as Prepared Dataset identity.
- [ ] Tests cover provider misses, optional SDK availability, terminal failures, local-first behavior, and
      deterministic physical order.
