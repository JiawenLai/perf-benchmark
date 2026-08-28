---
status: superseded
superseded_by: ADR-0060
---
# Keep profile detection rules with each profile

Every Dataset Compatibility Profile Plugin publishes its own probe alongside its identity, version, strict configuration model, capabilities, and Record Normalizer factory. The Profile resolver contains no dataset-name or field-shape table: it supplies the common bounded probe, invokes every installed Profile, applies the fixed unique-match rule, freezes the resulting binding, and records the evidence. This lets repository-external Profiles become detectable when installed without requiring a host release, while keeping global selection policy and conflict handling consistent in the host.
