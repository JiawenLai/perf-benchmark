# 12 — Drive Scheduling Policies from the Global Seed

**What to build:** Make arrival, think-time, admission, ready selection, and other stochastic scheduling decisions derive isolated streams from the same top-level Global Seed.

**Blocked by:** 11 — Drive Random Generation from the Global Seed.

**Status:** resolved

- [x] Scheduling and workload policy configuration no longer exposes module-local seeds.
- [x] Arrival processes, think-time distributions, admission choices, and ready selection use stable domain-separated derivation.
- [x] Trial identity and stable event ordinals isolate repeated Trials without using shared mutable random state.
- [x] Non-random policies never read the Global Seed.
- [x] Retired local seed input is rejected without aliases or migration behavior.
- [x] Determinism tests cover repeated Trials, Session workloads, worker timing differences, and persisted scheduling facts.

## Answer

Removed all scheduling-local seed fields from strict workload and policy configuration. Runtime
components now derive isolated draws from `SchedulingRandomness`, keyed by the top-level Global
Seed, a stable semantic Trial identity, domain label, and stable event ordinal. Arrival, think
time, weighted admission, and random ready dispatch no longer share a mutable RNG. Randomness
facts persist separately from plugin bindings; deterministic policy paths do not construct or read
the Global Seed stream. Retired seed examples were removed from scheduling documentation.

Verification: focused scheduling, phase, adaptive, runtime-graph, unified-load-engine, and code
size tests (`185 passed`); Ruff, compileall, and diff check passed. Full non-E2E validation was
attempted but the shared worktree has unrelated cache lifecycle and timing-budget failures.
