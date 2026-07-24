# 08 — Deep-freeze frozen plugin bindings

**What to build:** Frozen plugin bindings remain immutable through every nested configuration and
capability value, so a Run manifest and every identity derived from it cannot change after graph
freeze.

**Blocked by:** None — can start immediately.

**Status:** resolved

- [x] Nested mappings and sequences in binding configuration and capabilities cannot be mutated after
  construction.
- [x] Serialization returns detached values and cannot expose references that mutate a frozen binding.
- [x] Manifest and identity values remain stable after attempted mutation of either the original input
  or a serialized output.
- [x] Public ComponentGraph freeze tests cover representative nested configuration without relying on
  private helpers.
- [x] Focused tests, Ruff, compile checks, and diff checks pass.

## Resolution

Plugin specs and bindings recursively freeze nested mappings, sequences, and sets. Manifest serialization
returns detached JSON values, and public ComponentGraph tests prove source/output mutation cannot change
the frozen manifest or hash.
