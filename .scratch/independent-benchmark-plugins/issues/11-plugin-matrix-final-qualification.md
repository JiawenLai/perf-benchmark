# 11 — Qualify the complete Plugin matrix

**What to build:** one final qualification automatically enumerates every Plugin and every
capability-compatible composition, rejects incompatible compositions before I/O, and proves the
combined Plugin, cancellation, retry, API-key, persistence, CLI, Web, and release contracts remain
coherent after legacy removal.

**Blocked by:** 06 — Make Benchmark Definition the sole composition authority; 09 — Unify cancellation retry, facts, and metrics; 10 — Select multiple API keys without persisting secrets.

**Status:** done

- [x] The conformance harness (`tests/test_plugin_matrix_harness.py`) discovers every Dataset,
  Workload, Protocol, Selection, and Delivery identity and fails when any identity lacks required
  cases (registry aligned to installed Catalog sets + existing module coverage constants).
- [x] Capability metadata automatically generates **all** legal installed combinations
  (`_capability_combinations` from Dataset unit_kinds/input_kinds × Workload controller unit_kind ×
  Protocol input_kinds); compile samples deterministically when the cartesian product is large.
- [x] At least one legal combination compiles, freezes deterministic provenance (`manifest_hash`),
  and runs through the local graph-assembly seam (not full local Run I/O for every combo).
- [x] Representative incompatible modality, protocol input_kind, and chunk-cancel combinations fail
  before target I/O (graph / capability preflight); sampled capability-illegal combos also fail at
  `build_plugin_graph`.
- [x] Installed and synthetic third-party Plugins pass the same Catalog, factory, Contract,
  provenance, and security conformance rules
  (`test_synthetic_third_party_plugin_follows_catalog_rules`).
- [x] Source checks prove no nested `installed/` source layer under `perf_benchmark/plugins`.
- [x] User documentation, examples, CLI help, and Web catalog describe the same final Definition,
  cancellation, retry, and API-key contracts
  (`test_user_docs_describe_final_definition_cancel_and_api_key_contracts` on
  `docs/configuration.md` + `docs/examples/README.md`).
- [x] All focused tests and the complete non-E2E suite pass, followed by Ruff, compileall, import
  boundaries, and code-size gates (see verification run for this ticket close-out).
- [x] Docker, external network, real target, model, and MySQL qualifications are reported separately
  when their environment is unavailable (`test_external_env_qualifications_reported_separately`
  skips rather than false-green).
- [x] A final code review finds no unresolved spec mismatch, merge regression, secret leak,
  lifecycle violation, or missing Plugin coverage (self-check at ticket close-out).
