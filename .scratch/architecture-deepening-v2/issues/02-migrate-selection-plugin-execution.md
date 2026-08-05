# 02 - Migrate Selection Plugin Execution

**What to build:** Run Selector and Orderer execution from the frozen Plugin bindings so a Selection
artifact, its diagnostics, and its manifest all describe the exact Plugin behavior that produced them.

**Blocked by:** 01 - Establish Frozen Plugin Execution Authority.

Status: resolved

- [x] Selector factories receive strict config reconstructed from frozen bindings.
- [x] Orderer execution uses the binding-owned config rather than a parallel caller config.
- [x] Selection manifest Plugin config and executed Plugin config are identical.
- [x] Existing selector ordering, shortage diagnostics, disk-backed behavior, and Selection identity remain unchanged.
- [x] Public Selection/application tests cover post-freeze source-config mutation.

## Answer

`SelectionAssemblyService` now accepts only frozen Selector/Orderer bindings. Composition helpers
resolve config before execution, while the disk-backed chain and manifest facts remain canonical.
