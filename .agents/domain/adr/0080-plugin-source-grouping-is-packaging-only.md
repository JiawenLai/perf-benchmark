# Plugin source grouping is packaging only

Status: accepted

> ADR-0094 replaces Catalog / Activation terminology with `PluginRegistry`, `PluginSpec`, and `PluginInstance`.
> Source grouping remains packaging only.

Plugin implementations may live together under
`perf_benchmark/plugins/{dataset,workload,protocol,selection,delivery}` and may be published in one distribution to
keep maintenance coherent. Source location and packaging do not classify a Plugin as installed or third-party:
every Plugin has the same identity, configuration, lifecycle, failure fate, manifest, factory, conformance rules,
contracts, and discovery path, and the Catalog binds every Activation independently. During integration, the
current `main` Plugin architecture is authoritative; useful behavior from divergent work is ported into those
boundaries and superseded organization is removed rather than retained through compatibility layers.
