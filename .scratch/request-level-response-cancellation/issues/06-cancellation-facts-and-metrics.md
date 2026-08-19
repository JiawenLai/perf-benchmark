# 06 — Persist cancellation facts and project cancellation metrics

**What to build:** operators can audit why and when every policy cancellation occurred, while reports separate
expected user abandonment from service errors and complete-response performance.

**Blocked by:** 04 — Execute chunk and time cancellation in LoadEngine; 05 — Retry cancelled Logical Requests consistently.

**Status:** complete — commits `e1ce77f`, `67ac00e`, `1460259`; result facts and metrics tests pass.

- [x] Attempt facts persist cancellation reason, trigger dimension, sampled thresholds, observed chunk count, elapsed time, propagation mode, and retry relation without payload content.
- [x] Normalized cancellation configuration is frozen in Run/Trial provenance.
- [x] Policy cancellations contribute to offered, admitted, Attempt, and dedicated user-cancel counts/rates, but not service/client error rate.
- [x] Complete-response E2E, TPOT, output throughput, and goodput exclude cancelled Attempts.
- [x] Partial TTFT/token/chunk observations remain auditable separately from successful-response aggregates.
- [x] A Logical Request that succeeds after cancelled retries contributes one logical success while every cancelled Attempt remains visible.
- [x] Existing external, drain, timeout, and policy cancellations remain distinguishable.
- [x] Result store, projection, metric catalog, exporter, and retry-history tests pass.
