---
status: superseded
superseded_by: ADR-0094
---

# Separate Plugin Activation, Provider Binding, and scheduler Policy

The previous runtime reused `PluginActivation.factory` for four different things: an installed Plugin
factory before Definition compilation, a typed Host provider after compilation, a scheduler-private policy
builder, and an already-created diagnostics object. Its meaning therefore depended on which phase and caller
held the value. The TUI also inspected concrete Dataset Plugin subclasses to discover Profile metadata.

An installed `PluginDescriptor` now owns the factory and static capabilities. `PluginActivation` owns only
the user-selected identity, normalized configuration, scope, criticality, and manifest. Catalog compilation
creates one `PluginBinding` per Host Contract; that binding owns the typed provider used by the runtime graph.
The running graph is catalog-free and never changes a field's meaning. Dataset Profile and source-backed
capabilities are manifest data, so TUI and other Hosts do not import Plugin implementation classes.

Scheduler-private arrival, admission, ready-selection, think-time, context, and error rules are not Plugins.
They use the engine-owned `PolicyBinding` value and remain inside `SchedulingResolution`. Only the complete
Workload provider appears in the public `PluginGraph`.

This follows two proven shapes without copying their product-specific complexity:

- pi separates extension discovery/registration from its bound runtime and exposes UI contributions through
  Host-owned contracts instead of implementation-class inspection.
- nano-vllm keeps request state, scheduler decisions, and engine orchestration as different concepts joined
  by small concrete values rather than a generic plugin container.

There is no compatibility facade for `Catalog.create_provider`, runtime `PluginActivation.factory`, or private
policy Activations. Callers use `Catalog.bind(...).provider`, `PluginBinding.provider`, and `PolicyBinding`.
