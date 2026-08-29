---
status: accepted
---

# Compile Definitions without an Effective Config Adapter

`compile_definition()` returns one immutable `BenchmarkCompilation` containing the validated
`BenchmarkChassisDefinition` and the ordered `PluginInstance` values created by the Registry. Dataset,
Selection, Workload, and Protocol accessors expose the Chassis-owned typed providers from those instances;
Delivery and Observation Plugins remain ordered instance collections. The compiler does not flatten those
providers into a second configuration model, copy Plugin configuration into parallel fields, or attach providers
through private attributes.

Application preparation consumes the compilation directly, resolves resources, and creates a Registry-free
`PluginGraph`. The resulting `ExecutionPlan` carries only the frozen execution configuration and typed runtime
objects needed after preparation. Run provenance persists a sanitized compilation manifest plus the resolved
configuration; manifests are evidence and never become executable provider adapters.

Canonical `Sample`, `Corpus`, normalization rejection, and record serialization values are physically owned by
`perf_benchmark.corpus`. `datasets/preparation` owns storage, cache, route, generation, and preparation-ledger
implementations only. It does not re-export canonical Corpus records.

The retired `EffectiveConfig`, private provider attributes, configured-delivery reconstruction helpers, and old
canonical-record exports are deleted without a compatibility layer. This decision extends ADR-0094 and makes its
stable-object boundary explicit at Definition compilation and package ownership.

## Consequences

- Definition compilation has one result type: `BenchmarkCompilation(chassis, instances)`.
- A Plugin provider is created exactly once and remains attached to its `PluginInstance` through preparation.
- Runtime code receives `PluginGraph`, `ExecutionPlan`, and typed providers instead of reopening Plugin config.
- `corpus/records.py` is the canonical import and implementation location for `Sample` and `Corpus`.
- Adding a Plugin changes its package and Definition entry; it does not require editing a flattened central model.
