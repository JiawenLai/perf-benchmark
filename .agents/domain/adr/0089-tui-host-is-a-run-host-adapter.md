---
status: accepted
---

> ADR-0094 replaces Catalog terminology with the unified `PluginRegistry`; the TUI Host boundary remains in force.

# TUI Host is a Run Host adapter, not a Catalog Plugin

Interactive terminal control for composing a Benchmark Definition and driving one Run belongs to Chassis as TUI Host, a Run Host adapter beside Web and headless. It is not a Catalog Plugin, not a reporter, and not a replacement for `run`. Operators enter it with `perf-benchmark tui`; `run` stays the non-TTY path. TUI compiles Definitions through the same Configuration Sources as headless `run`, executes via in-process Headless Run Service, scrapes Observation Exposition for self-observation, and reads Result Projection for formal tables. Extra UI panels may later mount through the UI contribution API; v1 ships none.

## Considered Options

- TUI as a Catalog Plugin or `console-reporter` upgrade. Rejected: watching a Run is not a Plugin Set membership, and reporter scope cannot host guided config or `/run`.
- Replacing `run` when stdout is a TTY. Rejected: CI and scripts must keep an unchanged headless command.
- Out-of-process worker like Web. Rejected: TUI is a one-shot interactive session; scrape and Headless Run Service work in-process if TUI never reads the in-process registry.

## Consequences

- Layout and composer live in Chassis. Benchmark Plugins are selected through the Plugin Catalog, not hard-coded TUI lists.
- A `console-reporter` Activation must not paint a second Rich progress UI during a TUI session.
