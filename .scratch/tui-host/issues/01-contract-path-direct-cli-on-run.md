# 01: Contract-path Direct CLI on `run`

**What to build:** An operator can set any Benchmark Definition field from `perf-benchmark run` using contract- or Activation-Name-addressed Direct CLI (`--dataset.path`, `--workload.concurrency`, `--protocol.base-url`, `--activation.<name>.*`, `--dataset-plugin`, …). `--set` index paths remain as an alias. No YAML plus required-contract flags compiles; missing required contracts fail with input/validation. Secrets stay rejected. `--dataset-profile` and comma-separated concurrency lists are rejected.

**Blocked by:** None (can start immediately)

**Status:** resolved

- [x] Direct CLI overlays beat `--set` beat YAML for unique required-slot fields
- [x] `--dataset-plugin` / `--workload-plugin` / `--protocol-plugin` change Plugin Identity; `--set activations.N.plugin` still fails
- [x] `--activation.<name>.*` overlays 0..N Activations by name; index Direct CLI is rejected
- [x] Nested YAML-literal objects and whole-list replacements compile; unknown paths for the selected Plugin fail closed
- [x] No-YAML required-contract assembly compiles or fails like incomplete YAML (exit 2)
- [x] Tests live at the Definition Configuration Source compilation seam

## Answer

Contract-path Direct CLI is compiled through `load_effective_config`. `split_direct_cli_argv` strips `--benchmark.*` / `--dataset.*` / `--workload.*` / `--protocol.*` / `--selection.*` / `--activation.*` / `--*-plugin` tokens before argparse on `run`. Hyphens map to underscores; values are YAML literals. `--set activations.N.plugin` remains forbidden. `--dataset-profile` and comma-separated concurrency lists are rejected. Tests: `tests/test_direct_cli.py`.
