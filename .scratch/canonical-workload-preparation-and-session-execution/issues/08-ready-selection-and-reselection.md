# 08 — Unify Ready Session Selection and reselection

**What to build:** Give both one-Turn and multi-Turn Execution Sequences one deterministic ready-selection mechanism, with round-robin as the baseline, seeded random as an alternative, and a separate probability controlling continuity preference after each successful non-final Turn.

**Blocked by:** 06 — Execute recorded-snapshot and live-text Context modes; 07 — Maintain the Active Session Window and exhaustion lifecycle

**Status:** resolved

**Answer:** Unified Session scheduling uses the shared `ReadySelectionPolicy` for both
fixed-active and request-rate Session workloads. It defaults to round-robin, supports only
round-robin and seeded random selection, advances its one global cursor only after a Turn
has dispatched, and preserves replacement admission order. A successful non-final Turn
receives at most one continuity preference only after it has re-entered ready state;
retries and skipped Turns follow their existing think-time paths without a reselection draw.
The policy stays downstream of admission, permits, concurrency, duration, and cancellation
boundaries. Ready selection and intermediate reselection draws derive from isolated Global
Seed domains. Focused policy, configuration, global-seed, and unified-engine tests cover
the selection, lifecycle, same-tick, retry, skip, replacement, and one-Turn paths.

- [x] `ready_selection` supports only `round-robin` and `random`, defaults to round-robin, and chooses a Session identity whose next declared Turn is dispatched.
- [x] Round-robin uses one stable global cursor across preferred and normal ready classes; only successful dispatch advances it, and replacement Sessions join the order tail.
- [x] Random selection uses an isolated Global Seed domain and produces reproducible dispatch order for identical frozen inputs.
- [x] `session_reselection_probability` is validated in `[0, 1]` and is evaluated only after a successful non-final Turn finishes think time and re-enters ready state.
- [x] Probability zero grants one continuity preference; probability one returns selection to the configured ready policy; intermediate values are deterministic from Global Seed.
- [x] A continuity preference is consumed by one dispatch and cannot bypass request-rate Permit, in-flight concurrency, arrival, admission, duration, or cancellation boundaries.
- [x] Retry performs no reselection draw and returns through existing retry delay; skip-turn follows think time into normal ready without a draw.
- [x] Existing fixed timing, thinking time, request-rate, historical, staircase, sinusoidal, and square-wave controls remain authoritative per Turn; no new pacing field or `session_sample_rate` alias exists.
- [x] Tests cover fairness, seeded random, preferred/normal class interaction, think-time boundary, retry/skip, replacement order, same-tick events, and single-Turn equivalence.
