# 09 — Materialize selected media only

**What to build:** Keep unresolved Media Locators in the complete Prepared Dataset and acquire, validate, and publish media only for selected workload inputs.

**Blocked by:** 05 — Select and materialize Conversation workloads.

**Status:** ready-for-agent

- [ ] Full-scope canonical validation preserves Media Locators without downloading unselected media.
- [ ] Selected materialization enforces media acquisition, content identity, per-item and aggregate bounds, and Protocol capabilities.
- [ ] Prepared Workload contains Media References rather than embedded bytes or unresolved source locations.
- [ ] Prepared Media Store is owned, leased, atomically published, and evicted with its Prepared Workload.
- [ ] Selecting 1000 Candidates localizes only media referenced by those selected Candidates.
- [ ] Load Execution never downloads or guesses media compatibility.
