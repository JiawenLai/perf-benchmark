# 08 - Remove Raw Sweep Point Decoding Paths

**What to build:** Contract the Sweep Point Evidence migration by deleting duplicate SQL filters,
statistic suffix parsing, tuple-index interpretation, and consumer-local qualification rules.

**Blocked by:** 06 - Migrate Local Sweep Evidence Consumers; 07 - Migrate Remote and CLI Sweep Evidence Consumers.

Status: resolved

- [x] No consumer independently decodes `repetition-v2` statistic names or availability conventions.
- [x] No consumer re-qualifies a persisted Sweep Point with a private threshold.
- [x] The canonical reader is the only supported read-side interpretation seam.
- [x] Import and architecture tests reject retired raw decoding paths.
- [x] Complete non-E2E report, CLI, repetition, and sync tests remain green.

## Answer

Duplicate consumer decoding and requalification paths were removed. Persisted statistic knowledge is
owned by `results.evidence`, and the complete non-E2E suite verifies the contracted surface.
