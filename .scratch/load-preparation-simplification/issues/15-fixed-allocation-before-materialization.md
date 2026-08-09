# 15 — Freeze Fixed Trial Allocation Before Materialization

**What to build:** Make fixed Trial Preparation finish Selection and freeze exact warmup/measured Allocation before constructing request-ready selected workload.

**Blocked by:** 04 — Complete the OpenAI Messages Profile Route; 10 — Validate Route Output and Run Target Preflight on Demand.

**Status:** resolved

- [x] Selection Demand is derived from Trial descriptions, warmup, Point Allocation, Repetition Allocation, and measured candidate demand.
- [x] Selection produces only Candidate identities and order before request-ready workload construction.
- [x] Fixed Trial Allocation freezes warmup and measured rank ranges before selected materialization starts.
- [x] Pool `fail` reports exact shortfall before token work, media localization, or request construction.
- [x] Pool `cycle` retains a finite nonempty Pool and represents wraparound with ordered rank ranges.
- [x] Prepared Workload contains only selected templates and remains shareable read-only by Trials using the same Selection.
- [x] Tests prove Allocation identity, phase separation, reuse/disjoint semantics, cycle behavior, and pre-materialization failure ordering.

Selection now publishes a `SelectionPoolRef` before request-ready materialization. Fixed
Trial preparation derives the exact candidate demand from frozen Trial descriptions,
allocates and hashes rank ranges against that pool, then materializes the immutable
Prepared Workload. Cycle keeps the full finite selected pool and hashes virtual rank
ranges; fixed `fail` shortages stop while the pool is still candidate-only.
