---
status: accepted
---

# Direct CLI is contract-path overlay, not a per-leaf argparse catalog

Every Benchmark Definition field is settable from the CLI without editing YAML, using paths isomorphic to the document: `--benchmark.*`, `--dataset.*` / `--workload.*` / `--protocol.*` / `--selection.*` for unique required-slot Activations, and `--activation.<name>.*` for multi-provider slots. Values are YAML literals validated against the selected Plugin Configuration Schema. `--dataset-plugin` (and siblings) explicitly change Plugin Identity. `--set activations.N…` remains an index-path alias with lower precedence. This partially supersedes ADR-0005's "only high-frequency named flags" clause and the later no-op Direct CLI implementation that refused to address Activations at all.

## Considered Options

- One argparse flag per schema leaf. Rejected: Plugin config is unknowable before Plugin identity, lists and maps do not flatten, and ADR-0005 already forbade auto-registering hundreds of options.
- Keep `--set activations.N` as the only overlay. Rejected: operators asked to configure every field from Direct CLI without memorizing YAML indices.
- `--dataset-profile` and TUI-private `--concurrency 8,16,32`. Rejected: Profile is bound by Dataset Plugin identity; Sweep Points belong in the Definition.

## Consequences

- `run` and `tui` share the same path language. Missing required contracts still fail closed (exit 2); the Host never fills a slot with an implicit Plugin except the documented selection default of `selection` + `{}` when assembling without YAML.
- `--set activations.N.plugin` stays forbidden; explicit `--*-plugin` flags are the only CLI Plugin Identity change.
