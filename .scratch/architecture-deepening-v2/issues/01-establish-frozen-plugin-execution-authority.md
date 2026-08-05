# 01 - Establish Frozen Plugin Execution Authority

**What to build:** A canonical execution contract in which each frozen Plugin binding owns the
normalized Plugin config and implementation used by Selection, Trial Planner, and Warmup Planner
execution. Legacy parallel config may be compared during migration, but never silently overrides the
binding.

**Blocked by:** None - can start immediately.

Status: resolved

- [x] Frozen binding config can be reconstructed into the strict Plugin config required by its factory.
- [x] Same-name/different-config inputs fail before Selection artifact publication or target I/O.
- [x] Binding identity, normalized config, capabilities, and factory remain deeply immutable after freeze.
- [x] Contract tests prove registry lookup is not needed during execution.

## Answer

`reconstruct_plugin_config` validates strict config solely from deeply frozen bindings. Execution
services receive binding-owned factories and no longer accept a parallel Plugin config authority.
