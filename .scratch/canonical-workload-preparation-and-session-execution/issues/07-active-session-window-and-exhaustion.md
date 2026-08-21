# 07 — Maintain the Active Session Window and exhaustion lifecycle

**What to build:** Let operators bound the number of admitted Sessions independently from in-flight Turn concurrency, keep the window replenished from frozen Trial Session Supply, and choose an explicit finite-supply exhaustion outcome.

**Blocked by:** 04 — Publish a unified Prepared Workload and bounded Feed; 05 — Prepare ShareGPT, LooGLE, and SWE Workload Views

**Status:** ready-for-agent

- [ ] Active Session Capacity bounds Waiting Sessions plus Running Sessions; in-flight concurrency independently bounds Running Sessions.
- [ ] Initial admission fills up to the lesser of configured capacity and frozen Trial Session Supply.
- [ ] A terminal completed or failed Session releases its active place immediately, and the next not-yet-admitted allocated Session fills the vacancy while supply remains.
- [ ] Sessions that sent every Turn are removed permanently from the current active window and cannot be selected again unless Allocation explicitly cycles the rank pool.
- [ ] Capacity greater than Source or Executable Session Population emits a warning with configured capacity and actual counts instead of failing or inventing Sessions.
- [ ] Actual active count may shrink below configured capacity as finite supply is consumed; diagnostics expose the reason and do not present capacity as a guarantee.
- [ ] `stop` completes when frozen supply is exhausted; `cycle` reuses only the frozen allocated rank pool and remains bounded by its configured demand and Trial duration.
- [ ] Tests cover capacity below/equal/above population, replenishment, simultaneous completions, failed Session release, stop, cycle, and runtime refusal to read unallocated Sessions.
