# 16 — Freeze the Adaptive Allocation Envelope

**What to build:** Prepare only the bounded worst-case Candidate envelope needed by an adaptive SLO search and allocate each generated Point from that immutable Pool.

**Blocked by:** 15 — Freeze Fixed Trial Allocation Before Materialization.

**Status:** resolved

- [x] The envelope accounts for seed prefix, search method, concurrency tolerance, repetitions, warmup, and Point/Repetition Allocation.
- [x] It reserves only the largest valid search path rather than the full integer concurrency domain.
- [x] Selection and Prepared Workload remain immutable throughout adaptive search.
- [x] Each Adaptive Sweep Point receives a complete frozen Trial Allocation before execution.
- [x] The next Point is derived only from completed persisted Trial Result Projections, never Online Observation.
- [x] Pool `fail` stops before an unallocatable Trial is created; Pool `cycle` never accepts an empty Pool.
- [x] Tests cover binary/interpolated search, bracket formation, tolerance, repetitions, stop precedence, and bounded reservation.

## Answer

Adaptive preparation freezes one worst-path `AdaptiveBudgetEnvelope` and one immutable
Selection/Prepared Workload before execution. Binary search reserves only its largest
midpoint branch; interpolated search reserves only the largest tolerance-bounded
result-driven sequence. Point and Repetition Allocation independently determine whether
warmup and measured candidates use the path maximum or path sum, and reused warmup groups
reserve their maximum span before the first Trial is issued so later Points cannot overlap
another repetition. Every generated Point receives a frozen hashed Allocation, and Load
Execution advances the cursor only after complete Persisted Run Facts have produced a
Trial Result Projection.

Ticket 16 recovery also fixes adaptive `cycle` ordering: an empty published Selection Pool now
fails before request-ready Selected Workload materialization. Focused tests cover this boundary,
pending-point ordering, and the explicit hard-failure/stop precedence.
