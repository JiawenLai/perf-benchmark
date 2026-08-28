---
status: superseded
superseded_by: ADR-0060
---

> Superseded: automatic detection eligibility for aliases superseded; explicit profile.kind + settings remain.

# Configure compatible profile schema variants

A Dataset Compatibility Profile may expose a small strict settings model for schema variants that preserve its normalization semantics, such as field aliases, nesting paths, and compatible optional fields. Built-in aliases remain eligible for automatic detection, while user-supplied mappings require an explicit `dataset.profile.kind`; changing semantic expansion, filtering, or workload-unit meaning requires another Profile rather than a generic host mapping DSL. This avoids one Plugin per harmless source-schema variation without moving dataset semantics back into central configuration.
