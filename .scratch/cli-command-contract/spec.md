# CLI Command Contract and Configuration Simplification

Status: implemented
Type: task

## Problem Statement

The benchmark tool has grown a CLI that exposes several overlapping configuration mechanisms and
command paths. The current entrypoint performs a separate logging parse, prints a startup Logo before
any command is known, and then delegates to a parser whose global options are only reliably accepted
before a subcommand. `run` exposes one generated option for nearly every Pydantic field as well as
short aliases, while other commands use unrelated argument conventions. This makes help difficult to
scan, creates avoidable mappings between public names and configuration paths, and leaves command
behavior inconsistent for automation.

The current command set also contains `run-plan`, which is a JSON batch orchestrator with no current
product requirement, and `profile-generation`, which exposes a profile-driven synthetic data path that
is being removed from the current product boundary. Secrets can currently be supplied through ordinary
configuration paths, which makes them part of configuration handling even though they must remain
runtime-only.

## Solution

Provide one coherent CLI contract for four commands: `run`, `stats`, `export`, and `sync`. Parse the
command line once, accept all operational and logging options after the selected subcommand, and remove
the startup Logo. Keep `run` usable with a Benchmark Case TOML, direct CLI values, or a mixture of both.
Use concise, stable direct options for common fields and retain canonical dotted paths through `--set`
for advanced configuration. Make help useful at two levels: normal command help for the stable CLI
surface and `run --help-config [SECTION]` for the complete TOML/`--set` field catalog.

Make `stats` operate either from the dataset/workload semantics in a Benchmark Case or from explicit
dataset arguments. An adapter that supports both independent and conversation units must have an
explicit builder in direct `stats` usage; no adapter-name heuristic may silently choose the unit kind.
Keep `export` and `sync` independent from Benchmark Case TOML. Make secrets runtime-only environment
inputs, standardize output streams and exit codes, and remove the current profile-driven generation
path while retaining explicit synthetic distributions as one plugin. A future Empirical Generation
Plugin is outside this change and will independently derive distributions from a source dataset.

## User Stories

1. As a benchmark operator, I want to run a complete Benchmark Case from one TOML file, so that a run is reproducible and reviewable.
2. As a benchmark operator, I want to launch a basic run without a TOML file, so that a smoke test does not require authoring a case file.
3. As a benchmark operator, I want to combine a TOML file with temporary CLI overrides, so that CI matrices can vary a small number of fields without copying case files.
4. As a benchmark operator, I want direct CLI options for common target fields, so that common commands remain short and readable.
5. As a benchmark operator, I want direct CLI options for common dataset fields, so that I can start a dataset check or smoke run with predictable arguments.
6. As a benchmark operator, I want direct CLI options for common workload fields, so that fixed concurrency and rate-based checks are easy to launch.
7. As a benchmark operator, I want direct CLI options for the result database and metadata, so that output and environment facts are explicit at invocation time.
8. As an advanced user, I want every non-secret configuration field to remain reachable through `--set PATH=VALUE`, so that reducing the common option surface does not reduce capability.
9. As a user, I want CLI values and enum values to use the same canonical values as TOML and Pydantic, so that I do not need to learn a second vocabulary.
10. As a user, I want the precedence between TOML, `--set`, and direct CLI values to be deterministic, so that the effective configuration is predictable.
11. As a user, I want `--debug` and logging options to work after any subcommand, so that command syntax is consistent.
12. As a user, I want `--help` to show a concise, useful command surface, so that I can find the normal path without scanning hundreds of generated options.
13. As an advanced user, I want a section-filtered full configuration catalog, so that I can discover types, defaults, constraints, and `--set` paths without reading source code.
14. As an operator, I want `--help` and `--version` to be free of an unsolicited startup Logo, so that shell, CI, and redirected output remain clean.
15. As a dataset operator, I want `stats` to report descriptive dataset facts without invoking the target service, so that I can validate data before spending network capacity.
16. As a dataset operator, I want `stats` to reuse the dataset and workload semantics from a Benchmark Case, so that its unit and conversation interpretation matches a later run.
17. As a dataset operator, I want `stats` to accept direct dataset arguments, so that I can inspect a source without preparing a full benchmark target configuration.
18. As a dataset operator, I want ambiguous adapter unit kinds to require an explicit builder, so that statistics cannot silently use the wrong independent/conversation interpretation.
19. As a reporting operator, I want `export` to work directly against a result database, so that post-process execution does not depend on the original Benchmark Case file.
20. As a reporting operator, I want successful exports to emit a machine-readable artifact summary, so that scripts can discover output paths and hashes.
21. As a synchronization operator, I want `sync` to operate directly on one database or a database directory, so that remote delivery can be retried independently of a benchmark run.
22. As a synchronization operator, I want `sync` to emit stable JSON counts, so that automation can distinguish attempted, delivered, and failed post-process executions.
23. As a security-conscious operator, I want target and MySQL secrets to come only from explicit environment variables, so that credentials are not placed in TOML, CLI history, or generic overrides.
24. As a security-conscious operator, I want secret values excluded from Run Provenance, logs, and result facts, so that audit data does not become a credential store.
25. As a user, I want invalid secret configuration paths to fail as configuration errors, so that accidental credential leakage is rejected rather than silently accepted.
26. As a user, I want invalid arguments and configuration to return one stable usage/configuration exit code, so that scripts can handle them uniformly.
27. As a benchmark operator, I want qualification failure and execution failure to have different exit codes, so that a valid but unsuccessful benchmark is distinguishable from an invalid invocation.
28. As a user, I want expected errors on stderr and normal results on stdout, so that JSON output can be consumed without filtering diagnostics.
29. As a plugin author, I want explicit synthetic distributions to remain one independently bound plugin, so that constant, uniform, normal, Poisson, Zipf, and custom weighted generation share one stable boundary.
30. As a plugin author, I want empirical generation from a source dataset to be a separate future plugin, so that it can evolve without coupling profile extraction to explicit synthetic configuration.
31. As a maintainer, I want the CLI contract tested at the command-dispatch seam, so that parser, configuration, output, and exit-code regressions are caught without exercising the benchmark engine.

## Implementation Decisions

- The top-level command set is exactly `run`, `stats`, `export`, and `sync`. Remove `run-plan` and `profile-generation` without retaining aliases.
- The root parser owns only version/help behavior. Public operational and logging options are registered on every subcommand and are accepted after the subcommand.
- The entrypoint performs one argument parse and initializes logging from the parsed command. It does not print a startup Logo.
- `run` accepts an optional Benchmark Case TOML. A missing TOML starts from direct options and defaults; missing conditional requirements are reported together before target I/O.
- `stats` accepts a Benchmark Case projection or direct dataset arguments. Direct values override the corresponding Case values. `stats` does not require unrelated target, results, or quality fields.
- Direct `stats` usage requires an explicit dataset builder when the selected adapter supports both independent and conversation units. Adapter-name heuristics are removed.
- `export` and `sync` do not accept Benchmark Case TOML. They operate from their command-specific arguments and persisted result facts.
- The non-secret precedence order is direct CLI value, later `--set` value, TOML value, then model default. A direct CLI value always wins regardless of argument ordering.
- The common direct CLI surface is deliberately curated and concise. It includes common target, dataset, workload, result database, metadata, and logging fields. It does not auto-register every schema field and does not expose a parallel canonical long-option set.
- Advanced fields use their canonical dotted TOML path through `--set`. Values and discriminated-plugin `kind` values are not translated into a second CLI vocabulary.
- Normal help describes the curated surface. `run --help-config [SECTION]` renders the full schema catalog with paths, types, required/default information, constraints, and direct-option mapping where one exists. It does not reveal secret values.
- `PERF_TARGET_API_KEY` is the only target API credential input. MySQL credentials continue to use `PERF_MYSQL_HOST`, `PERF_MYSQL_PORT`, `PERF_MYSQL_USER`, `PERF_MYSQL_PASSWORD`, and `PERF_MYSQL_DB`. Secret fields in TOML or `--set` are rejected, and no API-key CLI option exists.
- Runtime secrets are injected only at the runtime boundary and are excluded from the Benchmark Case, Run Provenance, logs, and result database.
- `run` emits human-readable progress and final run information. `stats` and `sync` emit JSON. `export` emits a JSON artifact summary containing generated artifact metadata. Errors go to stderr.
- Exit codes are stable: `0` success, `1` command execution or unknown internal error, `2` CLI/config/input error, `3` completed benchmark failed qualification, `4` benchmark failed to produce a valid result, and `130` user interruption.
- Expected command errors use typed CLI/configuration boundaries rather than catching every `ValueError`. Unknown exceptions are concise by default and include traceback only in debug mode/logging.
- The explicit synthetic distribution plugin remains responsible for configured constant, uniform, normal, Poisson, Zipf, and custom weighted distributions. Existing profile extraction, profile file loading, profile tokenizer validation, and profile-driven conversation-shape generation are removed.
- A future Empirical Generation Plugin will derive distributions and generation behavior from a source dataset directly. It is not part of this implementation and does not add a profile-generation CLI command.
- The primary test seam is CLI runtime/command dispatch. Existing parser, main, and command-handler boundaries are preferred; benchmark engine, protocol, and canonical result facts are tested only through existing contracts where a command change requires it.

## Testing Decisions

- Tests assert external behavior: accepted argv forms, parsed configuration, command routing, stdout/stderr, exit codes, secret rejection, and generated artifact summaries. They should not assert argparse internals or private helper call order.
- Parser tests cover the four command names, removal of `run-plan` and `profile-generation`, post-subcommand global options, concise direct options, help output, and `--help-config` section filtering.
- Configuration tests cover no-TOML direct startup, TOML plus direct overrides, repeated `--set` ordering, relative paths, conditional required fields, stats projection, and rejection of secret fields.
- Runtime tests cover the shared error mapping, `KeyboardInterrupt` 130, unknown failure 1, configuration/input failure 2, qualification failure 3, and invalid benchmark result 4.
- Output tests cover clean help/version output without a Logo, JSON-only stdout for `stats`, `sync`, and `export`, stderr-only errors, and export artifact metadata.
- Existing CLI exit-code and sync CLI tests are the prior art for command-level behavior. Existing configuration/application tests are the prior art for strict model validation and direct CLI construction.
- Synthetic plugin tests retain explicit distribution behavior and add regression coverage proving profile-driven inputs and profile dependencies are no longer accepted. Existing profile-only tests are replaced with tests for the retained explicit plugin contract.
- Tests should avoid target-network and large dataset execution for CLI contract cases; use monkeypatched command handlers and small temporary databases/datasets at the highest available seam.

## Out of Scope

- Implementing the future Empirical Generation Plugin.
- Designing or implementing a new profile schema, profile persistence format, or empirical distribution algorithm.
- Adding a multi-run plan/batch orchestration feature.
- Changing benchmark scheduling, protocol behavior, SQLite schema, metric formulas, qualification rules, or result fact semantics.
- Adding new top-level dataset preprocessing commands.
- Supporting automatic config-file discovery or arbitrary environment-variable mapping for ordinary configuration fields.
- Preserving removed command names or old direct-option aliases.
- Providing a universal `--json` switch; each command keeps its defined output contract.

## Further Notes

- The accepted CLI architecture decision is recorded in ADR-0005 and the new terms are recorded in the root domain context.
- Existing operational documentation still describes the pre-change generated-option and profile-generation behavior. It must be updated as part of implementation so that current-state documentation does not claim removed commands or options.
- The change should preserve bounded-memory dataset preparation and the existing application composition-root boundary.
