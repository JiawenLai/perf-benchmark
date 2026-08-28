# TUI Host (interactive Run Host adapter)

Status: ready-for-agent
Triage: ready-for-agent
Type: task

## Problem Statement

As a benchmark operator, I can already declare a Benchmark Definition in YAML and execute it with headless `run`, and I can scrape Chassis Observation Exposition, but I cannot sit in one terminal session that walks me through a real Definition, starts and cancels the same Run path as `run`, and shows live tool health plus unofficial in-trial latency curves without pretending those curves are Result Projection. The scratch Textual prototype has the layout and guided flow I want, but it mocks Load Execution, hard-codes Plugin identities, invents convenience flags that are not `run`, and draws live percentiles that the Result Read Model forbids.

I need a shipped TUI Host: a Run Host adapter, not a Catalog Plugin, that compiles the same Definition `run` uses, scrapes Observation Exposition for self-observation, charts unofficial arithmetic-mean series that vanish when the Trial ends, and freezes formal tables only from Result Projection.

## Solution

Add `perf-benchmark tui` as a TUI Host adapter beside `run` and `web`. It owns composer, transcript, guided config, and the live strip. It compiles a Benchmark Definition through the same Configuration Sources as headless `run` (YAML, `--set`, Direct CLI), starts and cancels one Run at a time through Headless Run Service in-process, scrapes Observation Exposition for self-observation, reads an Unofficial Live Series of in-trial arithmetic means for `ttft` / `tpot` / decode throughput, and after each Trial prints Load / Latency / Ops matrices from Result Projection only.

Direct CLI is a contract- or Activation-Name-addressed overlay isomorphic to YAML, not a per-leaf argparse catalog. `--set` remains an index-path alias. Guided config reads the frozen Plugin Catalog. No UI Plugin ships in v1. TUI-private concurrency sweeps are forbidden; Sweep Points come from the Definition.

## User Stories

1. As a benchmark operator, I want a `tui` subcommand, so that I can enter an interactive control plane without replacing headless `run`.
2. As a CI operator, I want `run` unchanged when stdout is not a TTY, so that pipelines keep working.
3. As a TUI operator, I want `tui` to fail when there is no TTY, so that a missing terminal is not silently turned into headless `run`.
4. As a benchmark operator, I want TUI to be a Run Host adapter, so that it cannot own a second Trial scheduler or Definition compiler.
5. As a Plugin author, I want TUI not to be a Catalog Plugin, so that watching a Run is not part of the Plugin Set.
6. As a benchmark operator, I want YAML `--config` to load at TUI boot, so that existing Cases open without retyping.
7. As a benchmark operator, I want `--set PATH=VALUE` at TUI boot, so that my existing overlays still work.
8. As a benchmark operator, I want composer `/perf-benchmark …` to parse like process argv, so that I can reconfigure without restarting the process.
9. As a benchmark operator, I want empty Enter at BOOT to start guided config, so that I can build a Definition without a file.
10. As a benchmark operator, I want guided config to list Dataset, Workload, Protocol, Selection, and optional delivery Plugins from the frozen Plugin Catalog, so that I never pick a hard-coded fake identity such as `jsonl-dataset`.
11. As a benchmark operator, I want Dataset Plugin identity to bind the Profile, so that I do not type a free `--dataset-profile` string beside a format Plugin.
12. As a benchmark operator, I want Loader Plugins to stay auto-dispatched, so that guided config never asks me to select a physical format Plugin.
13. As a benchmark operator, I want Selection to default to the unique `selection` Activation with empty config, so that a minimal Definition still compiles.
14. As a benchmark operator, I want optional delivery Activations to be opt-in in the wizard, so that reporters and exporters are not silently implied.
15. As a benchmark operator, I want READY to preview `benchmark` plus `activations` YAML, so that I can see the Definition I am about to run.
16. As a benchmark operator, I want `/edit` to re-enter guided config keeping current values, so that I can fix one field without starting over.
17. As a benchmark operator, I want `/back` and Esc to reverse one wizard step, so that I can undo a picker mistake.
18. As a benchmark operator, I want `/new` to reset the round, so that I can start another Definition in the same process.
19. As a benchmark operator, I want `/save [path]` to write the in-memory Definition as YAML, so that CI `run` can reuse it.
20. As a benchmark operator, I want `/save` never to overwrite the file I opened with `--config` unless I pass that path explicitly, so that comments and unprompted fields are not destroyed by accident.
21. As a benchmark operator, I want load and validate errors to stay inside TUI, so that a bad path does not kill the process.
22. As a benchmark operator, I want Direct CLI to set any Benchmark Definition field, so that I am not forced back to editing YAML or `--set activations.N` for leftover knobs.
23. As a benchmark operator, I want `--benchmark.seed` and `--benchmark.fact-store.database` to overlay Chassis fields, so that path language matches the document.
24. As a benchmark operator, I want `--dataset.path` to overlay the unique dataset Activation, so that I do not memorize activation indices.
25. As a benchmark operator, I want `--workload.concurrency` to overlay the unique workload Activation, so that closed-loop load is addressable by contract.
26. As a benchmark operator, I want `--protocol.base-url` / `--protocol.model` / `--protocol.stream` to overlay the unique protocol Activation, so that target fields are addressable by contract.
27. As a benchmark operator, I want `--selection.minimum-input-tokens` to overlay the unique selection Activation, so that Selection Policy leaves are addressable by contract.
28. As a benchmark operator, I want nested objects such as `--workload.slo.method` or a YAML-literal `--workload.slo='{…}'`, so that discriminated unions and maps still round-trip.
29. As a benchmark operator, I want list fields such as `benchmark.quality.goodput` replaced as a whole YAML literal, so that CLI does not invent `--goodput-0-metric` indices.
30. As a benchmark operator, I want `--activation.<name>.plugin` and `--activation.<name>.<config-path>` for 0..N slots, so that exporters and sinks are addressable by Activation Name.
31. As a benchmark operator, I want `--dataset-plugin` / `--workload-plugin` / `--protocol-plugin` to change Plugin Identity explicitly, so that I can swap a required-slot Plugin without YAML.
32. As a benchmark operator, I want `--set activations.N.plugin` to keep failing, so that index overlays cannot smuggle a Plugin swap.
33. As a benchmark operator, I want `--set activations.N.config…` to remain as an alias, so that old scripts do not break.
34. As a benchmark operator, I want Direct CLI to beat `--set` to beat YAML, so that Configuration Source order matches the glossary.
35. As a benchmark operator, I want `run` and `tui` to share the same Direct CLI language, so that I can copy a line between CI and the composer.
36. As a benchmark operator, I want no YAML plus required-contract flags to compile a Definition, so that a one-liner can start a Run when every required field is present.
37. As a benchmark operator, I want missing required contracts to fail with input/validation exit 2, so that the Host never fills a slot with an implicit Plugin.
38. As a benchmark operator, I want secrets rejected on CLI and YAML, so that API keys stay in the process environment.
39. As a benchmark operator, I want Tab completion of `/command` and contract-path flags from the selected Plugin Configuration Schema, so that I do not guess field names.
40. As a benchmark operator, I want `--concurrency 8,16,32` rejected, so that TUI cannot invent a private Sweep.
41. As a benchmark operator, I want `--dataset-profile` rejected, so that Profile stays bound to Dataset Plugin identity.
42. As a benchmark operator, I want `/run` to execute Headless Run Service, so that TUI and `run` share Load Execution.
43. As a benchmark operator, I want `/abort` to cancel the in-process Run, so that I can stop prepare or load without killing the terminal emulator.
44. As a benchmark operator, I want lifecycle cues for probe, dataset load or generation, normalize, workload materialize, Fact Store open, live metrics, and each configured save path, so that I watch preparation instead of raw logs.
45. As a benchmark operator, I want INFO logs to stay in `--log-file` / `PERF_LOG_DIR`, so that the transcript is not a logging dump.
46. As a benchmark operator, I want no mock Trial, so that live numbers and summary tables come from the real engine.
47. As a benchmark operator, I want TUI not to import the in-process metrics reducer or read `diagnostics_json` as the self-observation feed, so that ADR-0088 stays intact.
48. As a benchmark operator, I want Observation Exposition enabled for the TUI process when the YAML omits it, defaulting to `127.0.0.1:9108`, so that scrape has a listener without rewriting the Case file.
49. As a benchmark operator, I want YAML-declared exposition host/port respected, so that a lab bind is not overwritten.
50. As a benchmark operator, I want bind failure to open one guided host/port step, so that a busy 9108 is recoverable without leaving TUI.
51. As a benchmark operator, I want a second bind failure to block `/run`, so that I cannot watch an empty self-observation strip and believe the tool is healthy.
52. As a benchmark operator, I want the chosen exposition overlay kept in the in-memory Definition, so that `/save` can persist the working port.
53. As a benchmark operator, I want live self-observation charts and tables from scraped `/metrics` only, so that Grafana and TUI share one vocabulary.
54. As a benchmark operator, I want live in-flight, max in-flight, RSS, CPU, dispatch lag, feed starvation, client health, and finished counters on the live strip, so that I can see whether the tool itself is the bottleneck.
55. As a benchmark operator, I want unofficial TTFT, TPOT, and decode-throughput line charts, so that I can watch trend during Load Execution.
56. As a benchmark operator, I want those charts to be arithmetic means only, so that I cannot mistake them for P50/P99.
57. As a benchmark operator, I want the unofficial series labeled as unofficial, so that a disagreement with later Projection percentiles is expected.
58. As a benchmark operator, I want unofficial series stored only in a Chassis memory ring, so that a killed process cannot leave fake metrics in the Result Store.
59. As a benchmark operator, I want the ring discarded when that Trial's Load Execution ends, so that the next Trial starts empty.
60. As a benchmark operator, I want exporters, sync, and Run Provenance to be blind to unofficial series, so that official artifacts stay formal.
61. As a benchmark operator, I want unofficial live snapshots frozen into the transcript as display only, so that I can scroll history without promoting them to facts.
62. As a benchmark operator, I want informal progress (completed, ok, failed, rate, in-flight) on the live strip, so that I can see occupancy without opening SQLite myself.
63. As a benchmark operator, I want formal Load / Latency / Ops matrices only after Result Projection, so that TUI reports match `console-reporter` authority.
64. As a benchmark operator, I want TUI not to render a second Rich progress bar when a `console-reporter` Activation is present, so that the session has one live UI.
65. As a Headless operator, I still want `console-reporter` on `run`, so that CI progress is unchanged.
66. As a benchmark operator, I want a Definition Sweep to run as Chassis Sweep Points, so that allocation and qualification stay real.
67. As a benchmark operator, I want each Sweep Point's unofficial live snapshot and formal tables archived in the transcript, so that I can scroll compare without a private TUI sweep.
68. As a benchmark operator, I want a compare table after the last Sweep Point, so that I can see columns per point from Projection, not from live AM.
69. As a Web operator, I want Web to keep using its worker Run Host path, so that TUI in-process execution does not rewrite Web isolation.
70. As a TUI operator, I want `/help`, quit keys, transcript scroll, and ASCII fallback, so that the prototype's operable chrome survives productization.
71. As a Host maintainer, I want v1 to ship zero UI Plugins, so that live strip, wizard, and composer stay Chassis.
72. As a Host maintainer, I want the UI contribution API left in place unused, so that a later Analyzer panel can mount without a second Host type.
73. As a Host maintainer, I want Unofficial Live Series not published on Observation Exposition, so that Grafana cannot scrape unofficial AM as if it were tool health.
74. As a quality owner, I want adaptive planning to ignore unofficial series and scrape gauges, so that live AM cannot steer the next Sweep Point.
75. As a results consumer, I want Result Projection formulas unchanged, so that TUI is a reader, not a second metric authority.
76. As a docs reader, I want ADR-0089 (TUI Host), ADR-0090 (Unofficial Live Series vs Exposition), and ADR-0091 (contract-path Direct CLI) written, so that the next agent does not relitigate the grilling.
77. As a test author, I want Definition compilation tests without a TTY, so that Direct CLI CI stays cheap.
78. As a test author, I want TUI session tests to inject Headless Run Service and a scrape fixture, so that CI does not need a real inference target.
79. As a Windows operator, I want path quoting and ASCII mode from the prototype, so that `cmd.exe` is not required to draw Braille.
80. As an on-call operator, I want unavailable scrape gauges shown as unavailable, not zero, so that missing samplers are not faked.

## Implementation Decisions

- TUI Host is Chassis. It is a Run Host adapter like Web and headless, not a Catalog Plugin, not a reporter, not a replacement for `run`.
- Entry: new `tui` subcommand. `run` and `web` stay. No TTY → `tui` fails (input/validation), does not become headless.
- Process: one TUI process, Headless Run Service on Textual's asyncio loop. `/new` starts another round in the same process. No worker pool.
- Hard constraint: TUI must not import the in-process online metrics reducer, must not read the in-process exposition registry, must not use Trial `diagnostics_json` as the self-observation primary feed.
- Layout and interaction follow the scratch Textual prototype (composer + transcript + picker + live strip). Productize that chrome; do not invent a second information architecture.
- Phase machine from the prototype (keep these names):

```text
BOOT → CONFIG → READY → PREPARING → RUNNING → SUMMARY
```

BOOT accepts YAML / Direct CLI / empty Enter. CONFIG is Catalog-guided. READY awaits `/run`. PREPARING is real Workload Preparation cues. RUNNING shows the live strip. SUMMARY freezes Projection tables (and unofficial display snapshots).
- Voices in the transcript remain `you` and `bench`.
- Configuration Sources: YAML, advanced path override (`--set` index paths), Direct CLI (contract / Chassis / Activation Name paths). Precedence: Direct CLI > `--set` > YAML. Values are YAML literals. After Plugin identity is known, validate against that Plugin Configuration Schema; unknown paths fail closed.
- Required-slot addressing: the unique Activation providing `dataset`, `workload`, `protocol`, or `selection`. Flags `--dataset-plugin`, `--workload-plugin`, `--protocol-plugin` change Plugin Identity. `--set activations.N.plugin` stays forbidden.
- Multi-provider slots: `--activation.<name>.*` only. Direct CLI never addresses Activations by list index.
- Rejected Direct CLI forms: `--dataset-profile`, comma-separated concurrency lists, per-leaf argparse catalogs, implicit Plugin fill for missing required slots.
- No-YAML assembly: required-contract flags plus defaults (selection `selection` + `{}`, Chassis seed/fact-store defaults) must compile or fail like an incomplete YAML (exit 2).
- Wizard writes an in-memory Benchmark Definition through the same compiler. Default is not to write a file. `/save [path]` is explicit. Opened `--config` files are never auto-overwritten.
- Observation Exposition: if omitted, TUI process-local overlay `127.0.0.1:9108` (do not rewrite the YAML file). If present, respect user host/port. Bind failure → exactly one guided host/port step into the in-memory Definition → one retry. Second failure blocks `/run`. No fallback to `diagnostics_json`.
- Live strip, two planes:
  - Self-observation: scrape Exposition only (in-flight, max in-flight, RSS, CPU, dispatch lag, feed starvation, client health, finished counters).
  - Unofficial Live Series: Chassis in-memory ring of arithmetic means for `ttft`, `tpot`, and decode throughput; TUI charts those points; in-flight may also chart from scrape. No live percentiles. Label unofficial. Discard the ring when that Trial's Load Execution ends. Never persist to the Result Store, Projection, export, sync, or Run Provenance. Transcript freeze is display-only.
- Formal matrices: after Projection Execution, same Load / Latency / Ops classification as console reports. Unofficial AM may disagree with later P50; that is specified, not a bug.
- Sweep: execute the Definition's Sweep Points. Archive each Trial's unofficial display snapshot plus Projection tables. Compare table from Projection. Do not implement TUI-private sequential concurrency lists.
- `console-reporter` remains for `run`. During a TUI session, do not also paint Rich progress.
- UI contribution API stays; v1 registers no UI Plugin. Wizard reads Plugin Catalog; that is not a UI Plugin.
- Textual becomes a shipped dependency. Scratch prototype is the interaction source of truth, not a runtime import.
- Record ADR-0089 (TUI Host + `tui` subcommand), ADR-0090 (Unofficial Live Series vs Observation Exposition), ADR-0091 (contract-path Direct CLI, partially superseding ADR-0005's "high-frequency named flags only").

## Testing Decisions

A good test asserts operator-visible behavior: compiled EffectiveConfig, CLI exit codes, TUI phase transitions, scrape-backed live fields, absence of unofficial series in the Result Store, and Projection-backed summary tables. Tests must not assert Braille pixel patterns, private widget ids as the contract, reducer internals, sleep intervals, or SQL table names for unofficial data (there must be no such tables).

**Seam 1 — Benchmark Definition Configuration Sources (existing compiler)**

Drive YAML + `--set` + Direct CLI through the same load/compile entry `run` already uses:

1. Contract-path overlays beat `--set` beat YAML for a unique required-slot field (for example workload concurrency, protocol base URL, dataset path).
2. `--dataset-plugin` (and siblings) change Plugin Identity; `--set activations.N.plugin` still fails.
3. `--activation.<name>.*` overlays a named 0..N Activation; index Direct CLI is rejected.
4. YAML-literal nested objects and whole-list replacements compile; unknown paths for the selected Plugin fail.
5. No YAML with required-contract flags compiles; missing required contracts fail with input/validation.
6. Secrets on CLI/YAML still fail. `--dataset-profile` and comma-concurrency lists fail.
7. `run --help-config` / docs describe contract paths, not a per-leaf flag farm.

**Seam 2 — TUI Host session (new Run Host adapter boundary)**

Drive Textual `run_test` with injected Headless Run Service and a scrape fixture (no real inference target):

1. `tui --config` reaches READY; composer `/run` enters PREPARING then RUNNING then SUMMARY without mock ticks.
2. No TTY fails closed. Bad YAML stays in BOOT/error pane.
3. Empty Enter walks Catalog-backed CONFIG and produces a compiler-accepted Definition; `/save` writes YAML; opened `--config` is not auto-overwritten.
4. Exposition omitted → process overlay localhost:9108; bind fail → one guide → second fail blocks `/run`.
5. Live self-observation values change only when the scrape fixture body changes (not when a fake reducer is poked).
6. Unofficial AM points appear during RUNNING; after Trial terminal they are gone from Chassis; Result Store / Projection / export fixtures contain no unofficial series.
7. SUMMARY tables match Projection-backed console classification, not live AM.
8. Definition Sweep archives per-Trial display snapshots; compare table is Projection. Composer `--concurrency 8,16,32` is rejected.
9. A `console-reporter` Activation does not add a second progress UI in the TUI session.
10. Zero UI Plugin registrations in the shipped Catalog.

Prior art: `load_effective_config` / Direct CLI no-op tests; CLI exit-code tests; Observation Exposition scrape tests; Headless Run Service tests; scratch Textual `run_test` smoke (phase, composer `/perf-benchmark`, wizard, `/save` semantics) — product tests must replace mock Trial assertions with injected Run Host behavior.

## Out of Scope

- Replacing `run` or `web`, or merging TUI into `console-reporter`
- Catalog-selected TUI Plugin or shipping any UI Plugin in v1
- Grafana dashboards, OTLP, or a second live protocol
- Live formal percentiles, histograms, or unofficial AM on Observation Exposition
- Persisting Unofficial Live Series in the Result Store even as a dropped table
- TUI-private concurrency sweeps
- Reviving `--dataset-profile` or per-leaf argparse flags for every schema leaf
- Worker-process TUI (Web isolation stays Web's)
- Making Direct CLI the only way to add Activations without `--activation.<name>` YAML-literal plugin config (wizard and YAML remain valid composers)
- Redesigning Metric Catalog formulas or projection windows
- Target Diagnostics / DCGM / node_exporter on the TUI live strip
- Auto-writing wizard YAML without `/save`

## Further Notes

- Local issue tracker: this file is the parent spec. Tickets belong under `.scratch/tui-host/issues/`.
- Interaction prototype: `.scratch/tui-interaction-prototypes/` (Textual app + README). `index.html` stays deprecated wireframe.
- Glossary: TUI Host, Direct CLI Value, Observation Exposition, Unofficial Live Series, Result Projection, Plugin Catalog, Benchmark Definition.
- Related ADRs: 0005 (CLI contract, partially superseded on Direct CLI shape), 0078 (YAML Cases), 0082 (observation boundaries), 0088 (TUI scrapes Exposition).
- Confirmed test seams: (1) Definition Configuration Source compilation; (2) TUI Host session with injected Run Host and scrape fixture.
