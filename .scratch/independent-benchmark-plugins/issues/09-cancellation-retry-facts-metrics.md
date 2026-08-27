# 09 — Unify cancellation retry, facts, and metrics

**What to build:** cancellation participates in the complete Logical Request lifecycle, including
warmup, explicit retry eligibility, bounded backoff and exhaustion, durable Attempt history, redacted
provenance, and metrics that do not treat cancelled Attempts as successful responses.

**Blocked by:** 08 — Cancel one Attempt from Transport Runtime handoff.

**Status:** done

- [x] A cancelled Attempt retries only when its reason is configured and max retries are not exhausted.
- [x] Every retry creates a new Attempt while retaining Logical Request identity, ordinal, selection, and Session Turn.
- [x] Each retry Attempt samples fresh deterministic cancellation thresholds and uses bounded deterministic backoff.
- [x] Warmup and measured Attempts use the same cancellation and retry contracts without misclassifying warmup failures.
- [x] Durable facts retain cancellation trigger, sampled thresholds, observed chunks, elapsed time, propagation mode, retry linkage, and partial results without payloads.
- [x] Run and Trial provenance retain normalized cancellation/retry policy without secrets.
- [x] Policy cancellation metrics are distinct from target errors and cancelled Attempts are excluded from complete-response latency and throughput aggregates.
- [x] One end-to-end qualification proves cancellation, retry, SQLite facts, projection, and terminal Logical Request outcome together.

**Evidence:** `tests/test_unified_load_engine.py::test_cancellation_qualification_persists_retry_history_and_projects_logical_success`
(LoadEngine qualification), `tests/test_results_store.py::test_policy_cancellation_facts_and_metrics_survive_a_retry`,
`tests/test_run_provenance.py`, and Definition-path `tests/test_cancel_definition_qualification.py`
(`stream=false` + `cancel.time` + retry via `compile_mapping` → `run_benchmark`).
