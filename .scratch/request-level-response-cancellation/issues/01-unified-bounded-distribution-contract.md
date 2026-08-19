# 01 — Unify the bounded Distribution contract

**What to build:** one canonical, typed, bounded Distribution contract and sampler that dataset generation,
think time, and future cancellation thresholds can all use with the same names, validation, seeded sampling,
duration units, and integer conversion rules.

**Blocked by:** None — can start immediately.

**Status:** complete — commit `7649aee`; focused distribution/generation/think-time tests pass.

- [x] The public contract supports constant, uniform, normal, lognormal, exponential, poisson, zipf, weighted, and mixture distributions.
- [x] Every non-constant distribution has explicit valid bounds and samples the bounded conditional distribution without post-sample clamping.
- [x] Duration parameters require explicit `ns`, `us`, `ms`, `s`, or `m` units and normalize to integer nanoseconds.
- [x] Lognormal mean and standard deviation are expressed in final-value units.
- [x] Integer outputs use half-up conversion and reject values below the caller's positive minimum.
- [x] Deterministic keyed random streams are independent of scheduling order and unrelated distribution dimensions.
- [x] Dataset generation and think-time consumers use the canonical contract; duplicate schemas, aliases, and obsolete sampling implementations are deleted.
- [x] Focused distribution, generation, think-time, configuration, and seed tests pass.
