# 07 — Reserve the Adaptive Selection envelope

**What to build:** Prepare an Adaptive Run with a bounded worst-case Candidate budget so dynamically issued Trials never exceed the validated workload supply.

**Blocked by:** 06 — Derive Fixed Sweep and warmup demand.

**Status:** ready-for-agent

- [ ] The frozen adaptive contract produces a bounded Selection Demand before the first benchmark Attempt.
- [ ] Warmup and measured pools honor reuse/disjoint rules across every possible Trial path.
- [ ] Dynamically issued Trials claim only previously reserved immutable rank windows.
- [ ] Unused reserved Candidates remain unused and are never silently transferred into measured execution.
- [ ] An insufficient adaptive envelope fails during preparation rather than midway through target traffic.
