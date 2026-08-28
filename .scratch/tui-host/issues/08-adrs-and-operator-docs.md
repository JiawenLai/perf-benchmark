# 08: ADRs and operator docs

**What to build:** Record ADR-0089 (TUI Host + `tui` subcommand), ADR-0090 (Unofficial Live Series vs Observation Exposition), and ADR-0091 (contract-path Direct CLI, partially superseding ADR-0005's high-frequency named-flag-only clause). Operator docs describe `tui`, Direct CLI path language, live vs formal planes, and `/save`.

**Blocked by:** 01, 02, 03, 05, 06

**Status:** resolved

- [x] Three ADRs exist under the repo's domain ADR tree with sequential numbers
- [x] User-facing CLI/docs mention `tui` and contract-path Direct CLI
- [x] Docs do not teach live percentiles or TUI-private sweeps

## Answer

ADR-0089 / 0090 / 0091 are under `.agents/domain/adr/`. Operator docs: `docs/cli.md` (TUI Host + Direct CLI), `docs/configuration.md` (path language), `docs/features.md`, `docs/quickstart.md`, `docs/architecture.md`. Live AM is labeled unofficial; comma concurrency lists are documented as rejected.
