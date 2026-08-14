Status: complete
Type: task
Blocked by: 01-delete-parallel-selection

# Deepen Workload Construction

Make Workload Construction the sole owner of complete selected-candidate materialization and atomic Prepared
Workload publication. Keep candidate query, complete Execution Sequence membership/order, token/context/media/
protocol facts, identity, bounded staging, and rollback inside its public operation. Callers should provide an
immutable request and receive a published Prepared Workload without reopening raw sources or duplicating facts.

Acceptance:
- Request and Session views use one complete Execution Sequence materialization shape.
- Publication is atomic and failure cleanup leaves no partial artifact.
- Focused construction, canonical selection, and existing preparation tests pass.
