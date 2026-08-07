# 07 — Reserve the Adaptive Selection envelope

**What to build:** Prepare an Adaptive Run with a bounded worst-case Candidate budget so dynamically issued Trials never exceed the validated workload supply.

**Blocked by:** 06 — Derive Fixed Sweep and warmup demand.

**Status:** resolved

- [x] The frozen adaptive contract produces a bounded Selection Demand before the first benchmark Attempt.
- [x] Warmup and measured pools honor reuse/disjoint rules across every possible Trial path.
- [x] Dynamically issued Trials claim only previously reserved immutable rank windows.
- [x] Unused reserved Candidates remain unused and are never silently transferred into measured execution.
- [x] An insufficient adaptive envelope fails during preparation rather than midway through target traffic.

## Answer

Adaptive preparation computes a compact worst-case `AdaptiveBudgetEnvelope` before Selection, including
all possible search depths or interpolated concurrencies, repetitions, warmup, measured multiplier, and
reuse/disjoint rules. The adaptive cursor only claims rank windows from that frozen pool; it never
derives new ranks or reallocates unused reservations during target traffic.

Selection now enforces the envelope's final `required_units` immediately after Candidate Selection and
before Prepared Workload materialization. The adaptive budget, cursor, identity, and allocation suite
passes (21 tests), including very large concurrency envelopes with constant-size planning state.
