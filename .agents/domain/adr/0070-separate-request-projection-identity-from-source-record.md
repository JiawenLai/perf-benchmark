---
status: accepted
---

# Separate Request Projection identity from source Record identity

Request View candidates have a Profile-produced Request Projection Identity and retain lineage to the
representative Canonical Request Record. The projection identity is not an alias for `source_request_id`:
conversation-shaped data may use a conversation-scoped projection while the representative record remains one
specific final Turn. Prepared Workload, Trial Allocation, and runtime facts preserve both identities. Runtime
execution then derives the existing Logical Request and Attempt identities from the projection without changing
Session View's Session and Turn identities. The current relation has cardinality at most one projection per source
conversation: a conversation never silently expands into multiple prefix Requests. A future prefix benchmark
must be an explicit Profile/Projection mode with its own population and allocation semantics.
