---
status: superseded
superseded_by: ADR-0060
---
# Use three-state profile probe results

A Dataset Compatibility Profile probe returns `MATCH`, `INCONCLUSIVE`, or `NO_MATCH` with stable reason codes and structured evidence that excludes source payloads. `MATCH` means the source satisfies that Profile's published compatibility contract, not that it proves a particular dataset identity or that no other Profile could interpret it; automatic resolution determines uniqueness globally and binds only when exactly one installed Profile returns `MATCH`. A sole `INCONCLUSIVE` result is not enough, and numeric confidence, priority, or highest-score selection are forbidden. For an explicit Profile, `NO_MATCH` fails before normalization while `MATCH` or `INCONCLUSIVE` proceeds to full strict validation, separating cheap bounded evidence from authoritative preparation.
