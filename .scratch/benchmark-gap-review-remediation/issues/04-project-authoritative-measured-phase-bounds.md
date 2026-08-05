# 04 — Project authoritative measured phase bounds

**What to build:** Persist one authoritative measured interval per Trial and use it everywhere measured performance is projected. Warmup, idle setup time, and the timestamp of the first or last request cannot redefine the measured denominator.

**Blocked by:** None — can start immediately.

Status: resolved

- [x] Measured start and end are captured at the measured lifecycle boundary using the Trial monotonic clock and persisted as canonical Trial evidence.
- [x] A Trial without warmup and a Trial with warmup use the same measured-boundary contract; `TrialStarted` is not implicitly treated as measured zero.
- [x] The measured end represents the configured measured execution boundary, including an underfilled tail, rather than the timestamp of the last completed request.
- [x] Overall throughput, occupancy, successful concurrency, in-flight concurrency, active-session concurrency, underfill duration, and steady selection clip against the same measured interval.
- [x] Little's-Law concurrency uses the time integral of successful or in-flight lifetimes clipped to the selected overall or steady interval.
- [x] Tail underfill remains part of overall facts and duration but is excluded from an occupancy-qualified steady interval.
- [x] A missing or too-short steady interval remains unavailable with its reason and disqualifies capacity/sweep qualification without deleting overall facts.
- [x] Reprojection reads the persisted measured interval and reproduces the original window semantics; it does not infer bounds from current activity rows.
- [x] Tests cover no warmup, request warmup, first-turn Session warmup, zero measured completions, short steady state, delayed first admission, tail exhaustion, and Sessions crossing the boundary.
- [x] A regression test proves that warmup duration cannot cause measured events to be clipped against `(0, measured_duration)`.
- [x] Result-schema identity, projection/formula version, SQLite documentation, and report labels are updated if the chosen canonical fact representation changes.

## Answer

Implemented and verified through the canonical request lifecycle, frozen bindings, fresh-schema
SQLite, transactional projection, and append-only post-process execution seams. The final acceptance
evidence is summarized in this effort's `map.md`.
