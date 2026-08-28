# 04: Catalog-guided Definition + `/save`

**What to build:** Empty Enter at BOOT walks a guided config that lists Dataset / Workload / Protocol / Selection / optional delivery Plugins from the frozen Plugin Catalog (no hard-coded fake identities such as `jsonl-dataset`). READY previews YAML. `/edit` keeps current values. `/back` / Esc reverse one step. `/new` resets the round. `/save [path]` writes the in-memory Benchmark Definition; opened `--config` files are never auto-overwritten.

**Blocked by:** 02

**Status:** resolved

- [x] Wizard options come from Plugin Catalog + Profile-bound Dataset Plugin identities
- [x] Loader Plugins are not user-selected
- [x] Produced YAML compiles through the same Definition compiler as `run`
- [x] `/save` is explicit; `--config` path is not overwritten unless the operator passes that path
- [x] Load/validate errors stay in TUI

## Answer

Empty Enter at BOOT walks Catalog-guided CONFIG (Dataset / Selection / Workload / Protocol / optional delivery). Loader Plugins are not listed. `/save [path]` writes the in-memory Definition; opened `--config` is not overwritten unless that path is passed. Tests: `tests/test_tui_wizard.py`.
