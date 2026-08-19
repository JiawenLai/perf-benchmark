# 07 — Maintain the Active Session Window and exhaustion lifecycle

**What to build:** Let operators bound the number of admitted Sessions independently from in-flight Turn concurrency, keep the window replenished from frozen Trial Session Supply, and choose an explicit finite-supply exhaustion outcome.

**Blocked by:** 04 — Publish a unified Prepared Workload and bounded Feed; 05 — Prepare ShareGPT, LooGLE, and SWE Workload Views

**Status:** resolved

**Answer:** Session Trials use separate frozen limits for Active Session Capacity and in-flight Turns. The runtime admits from the bounded Prepared Workload Feed, terminalizes completed or failed Sessions before replacement, and records supply exhaustion plus capacity shortfall when finite supply cannot sustain the configured window. Session Supply now has an explicit `stop`/`cycle` policy; cycle requires a finite Trial duration and can only revisit ranks in the published Prepared Workload, while Allocation cycle remains bounded by its frozen demand. Dataset preparation warns with configured capacity, Source Session Population, and Executable Session Population whenever capacity exceeds either actual population. Focused runtime, feed, allocation, and configuration-preparation tests cover the required lifecycle and refusal boundaries.

- [x] Active Session Capacity bounds Waiting Sessions plus Running Sessions; in-flight concurrency independently bounds Running Sessions.
- [x] Initial admission fills up to the lesser of configured capacity and frozen Trial Session Supply.
- [x] A terminal completed or failed Session releases its active place immediately, and the next not-yet-admitted allocated Session fills the vacancy while supply remains.
- [x] Sessions that sent every Turn are removed permanently from the current active window and cannot be selected again unless Allocation explicitly cycles the rank pool.
- [x] Capacity greater than Source or Executable Session Population emits a warning with configured capacity and actual counts instead of failing or inventing Sessions.
- [x] Actual active count may shrink below configured capacity as finite supply is consumed; diagnostics expose the reason and do not present capacity as a guarantee.
- [x] `stop` completes when frozen supply is exhausted; `cycle` reuses only the frozen allocated rank pool and remains bounded by its configured demand and Trial duration.
- [x] Tests cover capacity below/equal/above population, replenishment, simultaneous completions, failed Session release, stop, cycle, and runtime refusal to read unallocated Sessions.
