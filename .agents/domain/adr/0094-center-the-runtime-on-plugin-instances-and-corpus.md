---
status: accepted
---

# Center the runtime on Plugin Instances and Corpus

The earlier Descriptor → Activation → Binding model, family-specific Plugin abstract bases, and
Loader-only catalog made the same extension lifecycle appear in several forms. The Benchmark Chassis now
uses one frozen `PluginRegistry`: every discoverable Plugin package exposes one `PLUGIN` and registers an
immutable `PluginSpec` containing its identity, kind, strict configuration model, factory, capabilities, and
version. Configuration compilation validates the Plugin-owned model and creates one `PluginInstance` containing
the normalized configuration and provider. A running Run retains only its frozen instances in `PluginGraph`;
it never reopens discovery metadata. There is no compatibility facade for Descriptor, Activation, Binding,
family abstract-base, or Loader-catalog APIs.

The same registry discovers Dataset, Loader, Selection, Workload, Protocol, Delivery, and Observation Plugins.
Loader Plugins remain automatically selected by resource locator rather than user-selected in a Benchmark
Definition. Dataset Plugins select source semantics and a Normalizer but do not perform I/O; Loader Plugins emit
bounded host-owned `InputBatch` values without interpreting those semantics. The Normalizer produces canonical
`Sample` values, and `CorpusEngine` validates source coverage and deterministic order before atomically publishing
a `Corpus`. Selection, materialization, and execution consume these canonical objects without reopening source
formats.

The Chassis has two orchestration loops with distinct ownership. `CorpusEngine` owns source-to-Corpus preparation;
`LoadEngine.run_trial()` owns Logical Request, Attempt, Permit, Session, and Turn progression. Application code
resolves resources and assembles the frozen `ExecutionPlan`; scheduler Policies remain private Engine values;
Protocol Plugins only encode and decode wire traffic; Result Plugins consume persisted facts or projections.
CLI and TUI are Run Host adapters over the same Definition compiler, registry, and application lifecycle.

Each in-tree identity lives at `plugins/<family>/<identity>/plugin.py`; source families are packaging only, peers
never import concrete peers, and a Plugin needs no family-specific base class. This deliberately follows pi's
small registration seam and nano-vllm's stable-object-plus-engine shape without adding hot reload, dependency
resolution, sandboxing, fallback providers, or a generic service container.

This supersedes ADR-0083, ADR-0087, ADR-0092, and ADR-0093. ADR-0079's Plugin independence and Chassis ownership,
ADR-0080's packaging-only source grouping, ADR-0082's runtime boundaries, ADR-0084's Dataset shape selection,
and ADR-0089's TUI Host boundary remain in force under the simplified object model.

## Consequences

- The stable extension objects are `PluginSpec`, `PluginInstance`, and the run-scoped `PluginGraph`.
- The stable preparation objects are `InputBatch`, `Sample`, and `Corpus`; source schemas stop at Normalization.
- Adding or removing a Plugin changes one identity package and startup registration, not Engine control flow.
- Exactly one Dataset, Selection, Workload, and Protocol instance is required; Delivery and Observation instances
  retain declared order and cardinality.
- `corpus/` is the public ownership boundary for canonical preparation objects, while
  `datasets/preparation/` remains their Arrow/Parquet, cache, route, and generation backend.
