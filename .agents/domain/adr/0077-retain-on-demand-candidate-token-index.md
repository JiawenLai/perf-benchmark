---
status: accepted
---

# Retain an on-demand Candidate Token Index

Candidate Token Index remains an optional reusable preparation artifact. Workload Preparation creates it
only when the Selection Policy declares an input-token bound; a Selection without token bounds does not
resolve or invoke a tokenizer for this purpose. The index contains one Selection Input Token Count and its
origin for each Workload Candidate, together with small metadata describing the Prepared Dataset, token
count contract, and any tokenizer identity and version used for missing source facts.

Existing Historical Prompt Tokens and Prepared Input Token Count facts are reused. Only missing values are
computed by the resolved current tokenizer in bounded batches. Selection queries the columnar facts through
DuckDB and does not expose a per-candidate database lookup API. The index is not copied into Canonical
Records and does not alter Prepared Dataset identity; its identity is derived from the source Prepared
Dataset and token-count contract so compatible Trials can reuse it.

The index is private to the corresponding Prepared Dataset cache scope. With `cache_policy = "reuse"`, it
is retained with that Prepared Dataset and can serve later Selections or Trials. With `cache_policy =
"run-scoped"`, it is removed during the same run-scoped cleanup as the Prepared Dataset. The system does not
add TTL, LRU, background eviction, or a separate retention configuration. A missing or identity-mismatched
index is atomically replaced during preparation; an old index is never used as a fallback.

The index is private to the corresponding Prepared Dataset cache scope. With `cache_policy = "reuse"`, it
is retained with that Prepared Dataset and can serve later Selections or Trials. With `cache_policy =
"run-scoped"`, it is removed during the same run-scoped cleanup as the Prepared Dataset. The system does not
add TTL, LRU, background eviction, or a separate retention configuration. A missing or identity-mismatched
index is atomically replaced during preparation; an old index is never used as a fallback.
