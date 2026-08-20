# 09 — Unify cancellation retry, facts, and metrics

**What to build:** cancellation participates in the complete Logical Request lifecycle, including
warmup, explicit retry eligibility, bounded backoff and exhaustion, durable Attempt history, redacted
provenance, and metrics that do not treat cancelled Attempts as successful responses.

**Blocked by:** 08 — Cancel one Attempt from Transport Runtime handoff.

**Status:** ready-for-agent

- [ ] A cancelled Attempt retries only when its reason is configured and max retries are not exhausted.
- [ ] Every retry creates a new Attempt while retaining Logical Request identity, ordinal, selection, and Session Turn.
- [ ] Each retry Attempt samples fresh deterministic cancellation thresholds and uses bounded deterministic backoff.
- [ ] Warmup and measured Attempts use the same cancellation and retry contracts without misclassifying warmup failures.
- [ ] Durable facts retain cancellation trigger, sampled thresholds, observed chunks, elapsed time, propagation mode, retry linkage, and partial results without payloads.
- [ ] Run and Trial provenance retain normalized cancellation/retry policy without secrets.
- [ ] Policy cancellation metrics are distinct from target errors and cancelled Attempts are excluded from complete-response latency and throughput aggregates.
- [ ] One end-to-end qualification proves cancellation, retry, SQLite facts, projection, and terminal Logical Request outcome together.
