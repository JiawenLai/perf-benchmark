# 05 - Build Canonical Sweep Point Evidence Reader

**What to build:** A canonical read-side module for `Sweep Point Evidence` that validates supported
formula versions, decodes persisted statistics, preserves point/metric availability, and returns
immutable typed evidence with bounded reads.

**Blocked by:** None - can start immediately.

Status: resolved

- [x] Supported formula-version selection is explicit and unknown versions fail clearly.
- [x] Statistic suffixes, anchor Trial storage, availability, qualification, and sample counts are decoded once.
- [x] Point-level qualification and metric-level availability remain distinct.
- [x] Malformed counts and inconsistent evidence fail without repairing persisted facts.
- [x] Reads are streaming or batched with high-water independent of full Run size.

## Answer

`results.evidence` is the canonical typed reader. It validates versions, counts, availability and
qualification, streams points, and enforces a constant per-point metric-fact bound.
