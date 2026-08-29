---
status: superseded
superseded_by: ADR-0094
---

# One package and one family-owned abstract Plugin class per identity

Each in-tree Plugin identity occupies one Python package under its family directory
(`plugins/dataset/gsm8k/`, `plugins/protocol/openai_chat/`, and so on). Families do
not share a single unified Plugin ABC. Dataset, Protocol, Workload, Selection,
Delivery, Observation, and Loader each own an abstract base whose required
properties match that family's compile surface; the Chassis implements the
corresponding envelope (descriptor, registration, `DatasetConfig` / `ProtocolProvider`
/ `WorkloadCompilation` / loader dispatch) on that class. A new instance Plugin
subclasses the family base and implements the abstract properties.

This supersedes the deferred per-shape Dataset packaging in ADR-0079 and the
`plugins/dataset/registry.py` auto-registration path in ADR-0084. ADR-0080 remains
in force for runtime composition: source grouping is still not a Catalog binding
rule.
