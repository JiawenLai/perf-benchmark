# 06 — Make Benchmark Definition the sole composition authority

**What to build:** after all installed capabilities use executable independent Plugins, contract the
former public composition model so Benchmark Definition, Catalog, Activations, Contract Bindings, and
Run Snapshot are the only configuration and provenance authority across CLI, Web, and headless Runs.

**Blocked by:** 02 — Complete Dataset and Selection Plugins; 03 — Complete the Workload Plugin roster; 04 — Complete the Protocol Plugin roster; 05 — Complete Delivery Plugins.

**Status:** done

- [x] Remove Plugin-name-tail Delivery kind dispatch (`_delivery_kind` suffix stripping) and the
  `builtin/` Catalog resolve alias. Keep `PluginGraph` for runtime binding validation; Slot
  cardinality (`_SLOT_CARDINALITY`) validates **public contract cardinality** only
  (workload / protocol / delivery / observation), not legacy multi-Slot public composition.
- [x] Remove legacy `builtin/` resolve alias and Delivery name-tail translation; no silent
  Delivery kind fallback for unknown Plugins (raises `ValueError`).
- [x] Missing or excessive Contract providers fail explicitly; no provider is inferred from name,
  install order, or defaults outside its schema (`tests/test_definition_authority_contraction.py`).
- [x] CLI `direct_config_overrides` returns empty; `--set` cannot append a new Activation index
  (`override path has no Activation index`). Overrides may still edit fields on existing Activations
  but `--set activations.N.plugin` / `activations.N.name` are rejected
  (`test_set_cannot_replace_activation_plugin_or_name`).
- [x] CLI, Web, and headless Runs compile one Benchmark Definition through the same composition root
  (`test_cli_web_headless_share_composition_root` plus behavioral coverage in
  `tests/test_run_host_convergence.py`).
- [x] Run Snapshot / provenance uses public `plugin_set` rather than private policy component
  fragments.
- [x] Import-boundary and source searches prove no `perf_benchmark.plugins.installed` package path;
  private policy Plugin names are not installable.
- [x] Focused configuration / definition / catalog / Delivery tests pass after contraction
  (`test_definition_authority_contraction`, `test_independent_plugin_catalog`,
  `test_pluginized_definition`, `test_delivery_plugins`).
