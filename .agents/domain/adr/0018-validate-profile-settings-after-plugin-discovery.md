---
status: superseded
superseded_by: ADR-0060
---

> Superseded: Omitting dataset.profile for automatic resolution superseded; explicit kind+settings envelope remains.

# Validate profile settings after plugin discovery

Explicit Dataset Compatibility Profile configuration uses a host-owned envelope containing only `kind` and `settings`; the host first validates that envelope, discovers the named `ProfileDefinition`, and then delegates strict validation of `settings` to the Profile-owned model before freezing the binding and provenance. Omitting `dataset.profile` requests automatic resolution, while settings without an explicit Profile, unknown Profile identities, unknown setting fields, and invalid values fail before preparation. This replaces the centrally compiled Profile `Literal` without weakening configuration into untyped dictionaries or treating `auto` as a fictitious Plugin identity.
