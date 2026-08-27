---
status: superseded
superseded_by: ADR-0060
---

> Superseded: Automatic Profile Detection removed; explicit Profile required.

# Auto-detect only a unique dataset profile

`dataset.profile` may be omitted, in which case preparation evaluates every installed Dataset Compatibility Profile against a deterministic bounded probe and freezes the Profile only when exactly one produces conclusive evidence. Zero or multiple conclusive matches fail with candidate diagnostics and require `dataset.profile.kind`; an explicit Profile takes precedence but is still validated, and a selected Profile's normalization failure never triggers fallback to another candidate. This accepts occasional explicit configuration in exchange for reproducibility and protection against silently changing workload semantics as new external Profiles are installed.
