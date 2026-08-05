# 07 — Publish first-class robust Sweep Point evidence

**What to build:** Turn qualified repetition facts into a first-class Sweep Point result. Every metric carries its own evidence and availability state, robust point statistics are deterministic, and normal reports lead with the point median while retaining individual Trial detail.

**Blocked by:** 04 — Project authoritative measured phase bounds; 06 — Observe bounded measured-phase client peaks.

Status: resolved

- [x] The canonical result schema can represent a Sweep Point metric identity, window/statistic, formula version, valid sample count, expected count, missing count, availability status, unavailable reason, unit, and numeric robust statistics without encoding a reason as zero.
- [x] This development-stage schema replaces the current canonical schema directly and receives a new schema identity; no migration, compatibility reader, or in-place upgrade for old result databases is implemented.
- [x] The application never automatically deletes an arbitrary configured result database. An incompatible old schema fails clearly so a developer can explicitly delete it or choose a new path.
- [x] A repetition contributes to a metric only when its Trial completed and passed steady/capacity, sweep, and client-health qualification and actually contains that metric value.
- [x] `min_valid_repetitions` is enforced for each metric independently from point-level Trial counts.
- [x] A metric below its minimum persists `unavailable` with `insufficient_metric_samples` and its counts; no median, confidence interval, or zero substitute is published.
- [x] A qualified metric publishes median as its primary value plus arithmetic mean, MAD, coefficient of variation, minimum, maximum, 10% trimmed mean, and deterministic bootstrap median confidence bounds.
- [x] Bootstrap ordering and randomness derive from stable Run, Sweep Point, metric, statistic, seed, and formula identity, producing identical facts from identical inputs.
- [x] Reaggregation is transactional and idempotent: retry or resume replaces the same formula-version point projection without duplicating or deleting Trial facts.
- [x] Console and HTML reports present one Sweep Point summary before its repetition Trial details, show median/MAD/CI/sample evidence, and explain unavailable metrics.
- [x] Capacity/sweep conclusions cannot select a point whose required metric evidence is unavailable, even if another metric at that point has enough samples.
- [x] Canonical export and configured remote-result projection preserve Sweep Point evidence rather than silently substituting one Trial's value.
- [x] Tests cover three valid Trials with only one metric sample, failed/unsteady/client-unhealthy repetitions, identical samples, outliers, missing repetitions, resume reaggregation, deterministic output, report rendering, and remote payload shape.
- [x] Schema, formula, report, configuration, export, and remote-storage documentation use one Sweep Point availability contract.

## Answer

Implemented and verified through the canonical request lifecycle, frozen bindings, fresh-schema
SQLite, transactional projection, and append-only post-process execution seams. The final acceptance
evidence is summarized in this effort's `map.md`.
