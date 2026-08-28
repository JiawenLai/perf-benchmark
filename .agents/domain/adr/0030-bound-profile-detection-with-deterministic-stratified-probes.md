---
status: superseded
superseded_by: ADR-0060
---
# Bound Profile Detection with deterministic stratified probes

Profile Detection uses one host-owned, fixed, and versioned probe policy that selects files deterministically across the complete Dataset Selection Scope, reads bounded row ordinals from selected files, and enforces global file, row, byte, and execution limits. Every installed Profile receives the identical Dataset Probe, and provenance records the policy version, selected sources, ordinals, and truncation facts. A `MATCH` proves compatibility only for that bounded evidence; full normalization remains authoritative for every record, and a later incompatibility terminates preparation without rerunning Detection or falling back to another Profile. This avoids reading a large dataset twice while keeping automatic resolution reproducible and auditable.
