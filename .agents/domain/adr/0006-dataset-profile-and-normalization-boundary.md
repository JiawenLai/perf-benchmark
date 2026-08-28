---
status: superseded
superseded_by: ADR-0059
---

> Superseded: Loader Slot and automatic Profile resolution clauses superseded by ADR-0059 and ADR-0060; Profile owns Normalizer still stands.

# Select dataset profiles, not normalizers

Dataset configuration selects or automatically resolves a Dataset Compatibility Profile under `dataset.profile`; the Profile owns its configuration, version, capabilities, semantic expansion, intentional filters, and sole batch-in/batch-out Record Normalizer. A separate Loader Slot owns physical decoding and accepts either an explicit concrete Loader binding or an automatic binding request, while Profile code cannot select, wrap, or replace that Loader. The public `dataset.normalizer` and `dataset.adapter` names, Reader-wrapping Normalizers, and semantic Reader selection are not retained.
