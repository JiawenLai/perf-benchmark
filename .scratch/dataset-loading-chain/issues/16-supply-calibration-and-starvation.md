# 16 - Supply calibration and Input Starvation invalidation

**What to build:** Qualify each measured Trial's complete supply path before target traffic and immediately invalidate runs whose producer cannot sustain consumption.

**Blocked by:** 15 - Bounded runtime feed and prefetch.

**Status:** complete

- [x] Calibration completes within ten seconds before measured target I/O.
- [x] Observed row and byte production capacity is at least twice expected or warmup consumption.
- [x] Failed calibration prevents measured Trial start with an actionable reason.
- [x] Runtime Input Starvation immediately invalidates the Trial while retaining partial diagnostic facts.
- [x] Calibration and Trial manifests record throughput, headroom, waits, starvation, queue, and RSS evidence.
- [x] Confirmed text, multimodal, and dynamic-turn staircase thresholds are exercised.
