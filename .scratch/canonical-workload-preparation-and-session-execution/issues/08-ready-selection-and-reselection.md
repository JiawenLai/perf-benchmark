# 08 — Unify Ready Session Selection and reselection

**What to build:** Give both one-Turn and multi-Turn Execution Sequences one deterministic ready-selection mechanism, with round-robin as the baseline, seeded random as an alternative, and a separate probability controlling continuity preference after each successful non-final Turn.

**Blocked by:** 06 — Execute recorded-snapshot and live-text Context modes; 07 — Maintain the Active Session Window and exhaustion lifecycle

**Status:** ready-for-agent

- [ ] `ready_selection` supports only `round-robin` and `random`, defaults to round-robin, and chooses a Session identity whose next declared Turn is dispatched.
- [ ] Round-robin uses one stable global cursor across preferred and normal ready classes; only successful dispatch advances it, and replacement Sessions join the order tail.
- [ ] Random selection uses an isolated Global Seed domain and produces reproducible dispatch order for identical frozen inputs.
- [ ] `session_reselection_probability` is validated in `[0, 1]` and is evaluated only after a successful non-final Turn finishes think time and re-enters ready state.
- [ ] Probability zero grants one continuity preference; probability one returns selection to the configured ready policy; intermediate values are deterministic from Global Seed.
- [ ] A continuity preference is consumed by one dispatch and cannot bypass request-rate Permit, in-flight concurrency, arrival, admission, duration, or cancellation boundaries.
- [ ] Retry performs no reselection draw and returns through existing retry delay; skip-turn follows think time into normal ready without a draw.
- [ ] Existing fixed timing, thinking time, request-rate, historical, staircase, sinusoidal, and square-wave controls remain authoritative per Turn; no new pacing field or `session_sample_rate` alias exists.
- [ ] Tests cover fairness, seeded random, preferred/normal class interaction, think-time boundary, retry/skip, replacement order, same-tick events, and single-Turn equivalence.
