# 04 — Atomic Trial Projection publication

**What to build:** Use the bounded Trial evidence implementation to derive current metric points, Trial windows, quality and qualification decisions, diagnostics, and Trial terminal status, then publish them in one transaction through the existing projection seam.

**Blocked by:** 03 — Bounded Trial evidence read

**Status:** resolved

- [ ] Metric, window, quality, qualification, diagnostics, and Trial status decisions use one projection implementation.
- [ ] All projection writes commit atomically or roll back together.
- [ ] A calculation or write failure cannot leave a partially completed Trial projection.
- [ ] Projection does not modify Logical Request, Attempt, Session, or arrival facts.
- [ ] Current schema, formula version, quality semantics, availability rules, and frozen policy contract remain unchanged.
- [ ] Existing report, export, adaptive, and result-consumer behavior remains equivalent.
- [ ] Tests verify policy sourcing, rollback, immutable raw facts, and final public projection results.

## Answer

`TrialProjection.project(...)` remains the sole projection seam and publishes derived metric points,
windows, diagnostics, qualification, and Trial status in one transaction. Public tests cover rollback,
frozen policy sourcing, and byte-for-byte preservation of Logical Request, Attempt, Session, and
arrival facts.
