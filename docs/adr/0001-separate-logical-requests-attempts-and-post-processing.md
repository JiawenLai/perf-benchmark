# Separate logical requests, attempts, and post-process executions

Retrying reuses one logical `request_id` and creates a new `attempt_id`; headline totals, throughput,
and goodput count the logical request once, while every HTTP execution remains an auditable attempt.
Admission rejection and expiry are logical outcomes rather than HTTP failures. Run manifests remain
frozen records of benchmark execution, so each later export or remote sync is appended as a separate
post-process execution instead of rewriting the Run. This costs an additional fact boundary and schema
migration, but prevents retries from inflating throughput and preserves repeated export/sync history.
