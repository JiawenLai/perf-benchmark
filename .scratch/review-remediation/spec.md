# Review Remediation Specification

Status: resolved

## Supersession

The later canonical storage policy requires every Run to retain its local SQLite fact database.
References below to deleting a remote-only temporary database are historical requirements and are
superseded. MySQL is a durable projection and retry target, not a replacement fact authority.

## Problem Statement

The refactored benchmark now has the intended stage/plugin architecture, Logical Request and Attempt
split, and append-only Post-process Execution model, but several implementation boundaries are still
only partial or internally inconsistent. A fresh result database can be created, yet the schema is
still expressed as historical migrations that are no longer a supported product contract. Admission
terminal outcomes are weakly typed and their reasons are not durable facts. Dataset component
selection is frozen in a ComponentGraph and then partially derived again during preparation. Export
and remote-sync executions can be left without a terminal fact, can record placeholder plugin
identity, or can disappear when a remote-only run removes its local SQLite file. Independent Logical
Requests also walk through admission states without an AdmissionPolicy command actually deciding
Admit, Defer, or Reject.

These gaps make the new implementation harder to extend and prevent the persisted facts from proving
which components and lifecycle decisions actually produced a result.

## Solution

Complete the new architecture as one coherent contract. A newly created SQLite database uses one
canonical schema and incompatible existing databases fail explicitly; upgrading historical result
databases is not supported. Admission uses typed commands and terminal outcomes, preserving the
reason for rejected and expired Logical Requests. Dataset preparation consumes one resolved, frozen
dataset plan without deriving component choices a second time. Every export and remote-sync invocation
records its actual frozen plugin binding and reaches a completed or failed state. A successful MySQL
sync persists the completed Post-process Execution remotely while the canonical local SQLite database
is retained. Independent request scheduling delegates admission to a policy that
returns Admit, Defer, or Reject commands and applies them through the validated lifecycle.

The completed behaviour is verified through public service/CLI seams, plus real local Docker MySQL and
the already deployed Ollama inference service.

## User Stories

1. As a benchmark operator, I want a fresh run to create one canonical result schema, so that the schema version identifies one exact structure.
2. As a benchmark operator, I want an incompatible existing result database to fail before a run starts, so that old facts are never silently overwritten.
3. As a maintainer, I want historical result-database upgrades to be outside this release contract, so that the new implementation is not constrained by unsupported migration paths.
4. As a benchmark operator, I want every Logical Request to have one typed terminal outcome, so that invalid strings cannot corrupt statistics.
5. As a benchmark operator, I want a rejected Logical Request to retain its admission reason, so that rejection behaviour is auditable.
6. As a benchmark operator, I want a deferred request that reaches the Trial boundary to become expired with a reason, so that demand loss is distinguishable from an HTTP timeout.
7. As a benchmark operator, I want rejected and expired requests excluded from HTTP failure counts, so that service reliability metrics retain their meaning.
8. As a benchmark operator, I want retry Attempts to reuse the Logical Request identity and receive new Attempt identities, so that throughput and physical sends remain separately auditable.
9. As a dataset plugin author, I want preparation to execute the frozen Reader, Adapter, Transform, and Builder bindings, so that runtime behaviour matches the manifest.
10. As a dataset plugin author, I want component compatibility validated once in an authoritative resolved plan, so that graph construction and preparation cannot drift.
11. As a benchmark operator, I want selector and orderer bindings to remain independent of dataset parsing, so that sampling and supply order stay reproducible.
12. As a benchmark operator, I want every export invocation to append a new Post-process Execution, so that repeated exports retain their full history.
13. As a benchmark operator, I want export rendering, artifact hashing, and final status recording to share one failure boundary, so that no invocation remains indefinitely running.
14. As a plugin author, I want an export execution to record the actual plugin name, version, and effective invocation configuration, so that reports are reproducible.
15. As a benchmark operator, I want every remote-sync invocation to record the actual frozen result-sink binding, so that the execution history matches the ComponentGraph.
16. As a benchmark operator, I want a failed remote sync to remain retryable and retain a failed local execution fact, so that transient MySQL failures are diagnosable.
17. As a benchmark operator, I want each remote-sync retry to append a distinct execution, so that retries never overwrite history.
18. As a remote-only benchmark operator, I want the completed sync execution persisted in MySQL before local SQLite deletion, so that removing local storage does not erase the evidence of delivery.
19. As a remote report consumer, I want MySQL to expose append-only Post-process Executions associated with canonical Run IDs, so that sync history is queryable after the benchmark host is gone.
20. As a benchmark operator, I want local SQLite retained whenever remote delivery or remote execution persistence fails, so that recoverable facts are not destroyed.
21. As a workload-policy author, I want an immutable request admission snapshot and typed command result, so that policy code cannot mutate scheduler internals.
22. As a workload-policy author, I want Admit, Defer, and Reject to be explicit commands, so that new admission behaviour can be added without changing the LoadEngine main flow.
23. As a benchmark operator, I want a deferred Logical Request to be reconsidered at a later monotonic due time, so that delay is a real non-terminal state.
24. As a benchmark operator, I want a rejected Logical Request to start no Attempt, so that attempt/send statistics remain accurate.
25. As a benchmark operator, I want an admitted request to transition through scheduled and in-flight states before protocol execution, so that lifecycle observations describe actual work.
26. As a metrics consumer, I want offered, admitted, rejected, expired, Attempt, retry, and unmet Permit counts kept separate, so that request demand and physical execution are not conflated.
27. As a maintainer, I want built-in always-admit behaviour represented by a real policy binding rather than a hidden engine shortcut, so that the ComponentGraph records what occurred.
28. As a maintainer, I want registries and the ComponentGraph frozen before Trial execution, so that plugins cannot be replaced during a run.
29. As a release engineer, I want focused public-seam tests and the complete non-E2E suite to pass, so that each remediation is independently verifiable.
30. As a release engineer, I want a real Docker MySQL integration test and a real Ollama benchmark smoke test, so that persistence and request lifecycle contracts are verified beyond mocks.
31. As a maintainer, I want documentation and architecture alignment tables to distinguish complete and intentionally unsupported behaviour, so that future developers do not infer historical-upgrade support.
32. As a maintainer, I want the final diff reviewed independently against repository standards and this specification, so that passing tests do not mask an architectural mismatch.

## Implementation Decisions

- The result database contract is fresh-schema only. The implementation owns one canonical schema for
  newly created databases. It does not upgrade historical result databases. A non-empty database that
  does not match the supported schema identity fails explicitly before mutation.
- Existing result files and user data are never deleted or rewritten as part of compatibility handling.
  Canonical SQLite remains the local fact authority after successful or failed remote delivery.
- Logical Request admission terminal outcomes use a domain enum or equivalent closed type. Reducers,
  event publication, and persistence consume the same type; persistence is not the first validator.
- Rejected and expired Logical Request facts include a terminal reason. Defer remains non-terminal and
  includes an absolute monotonic due time plus reason.
- Independent request admission is policy-driven. The engine supplies an immutable snapshot and applies
  only typed Admit, Defer, or Reject commands. The built-in default is an explicit always-admit plugin.
- Rejection produces no Attempt. Expiry occurs only when a deferred Logical Request remains unresolved
  at the Trial boundary. An unmet Permit remains a separate arrival-process fact.
- Request lifecycle transitions remain centrally validated. Commands cause transitions; the engine does
  not pre-walk admission states merely to satisfy the type model.
- Dataset resolution produces one immutable Resolved Dataset Plan containing the selected bindings,
  their order, capabilities, and construction inputs. Preparation executes this plan without resolving
  registries or inferring unit kind, builder, transforms, or compatibility again.
- The prepared-dataset cache identity continues to include every effective dataset binding and its
  ordered configuration. Selector and orderer remain downstream selection concerns.
- Post-process execution records distinguish frozen plugin configuration from invocation metadata such
  as output path or outbox identifier. Both are persisted in the effective execution configuration.
- Export rendering, atomic artifact publication, hashing, and execution completion are one lifecycle.
  Any exception after execution creation attempts to record a failed terminal state before propagating.
- Remote delivery receives a typed execution description containing execution ID, canonical Run ID,
  plugin binding, and invocation configuration. It does not reconstruct plugin identity from outbox kind.
- MySQL stores canonical Run and Trial projections plus an append-only Post-process Execution table. A
  successful delivery transaction writes the projection and its completed execution fact durably before
  the caller marks the outbox delivered; local SQLite remains retained.
- A failed MySQL invocation remains a failed local execution and leaves the outbox pending. A later retry
  creates a new execution ID. If MySQL cannot be reached, local SQLite is retained.
- MySQL credentials remain secret and are excluded from execution configuration and manifests. Host,
  port, user, database, timeout, plugin version, and non-secret invocation metadata may be recorded.
- Documentation reports historical SQLite upgrade as unsupported, Request admission as command-driven,
  and remote-only sync history as durable only after the implementation and tests prove those claims.

## Testing Decisions

- Tests assert behaviour through existing public seams instead of private helpers. Implementation details
  may change without invalidating a test when the observable contract remains intact.
- The result-store/schema seam verifies creation from an empty path, exact canonical tables and columns,
  explicit rejection of an incompatible non-empty database, typed Logical Request facts, terminal reasons,
  Attempt identity, and append-only Post-process Executions. Historical upgrade fixtures are not tested.
- The export CLI and PostRunSyncService seams verify actual plugin name/version/config, repeated invocation
  history, render/hash/delivery failures, retries, and terminal statuses. Existing result export and sync
  tests provide the prior art.
- The component-graph-to-prepare seam verifies that a frozen custom binding is executed even when registry
  lookup is unavailable, and that all transforms preserve order and cache identity. Existing component
  freeze and dataset composition tests provide the prior art.
- The LoadEngine.run plus EventPublisher seam verifies Admit, Defer, Reject, expiry, retry identity, event
  order, and metric counts without reaching into mutable scheduler state. Existing fixed-concurrency,
  request-lifecycle, and result-store tests provide the prior art.
- CLI/application integration tests cover only critical cross-module lifecycles and continue to use bounded
  datasets. They do not replace focused unit/integration tests.
- A local Docker MySQL test verifies creation and querying of remote Run, Trial, and Post-process Execution
  facts while local SQLite remains independently usable. The test must use isolated test data
  and must not log credentials or prompt/response bodies.
- A smoke run against the already deployed local Ollama service verifies a real admitted Logical Request,
  Attempt creation, successful protocol result, and persisted metrics. It does not download a model or
  alter the service configuration.
- Each implementation ticket follows one red-green vertical slice at a pre-agreed seam. Focused tests,
  Ruff, and compile checks run throughout; the final gate includes lock verification, the complete non-E2E
  suite, Docker MySQL integration, Ollama E2E smoke, and a two-axis Standards/Spec review.

## Out of Scope

- Upgrading or migrating historical SQLite result databases.
- Deleting, rewriting, or importing existing user result databases.
- Repository-external Python entry-point plugin discovery.
- A generic mutable HookManager or untyped callback dictionary.
- Persisting raw prompt or response bodies.
- Changing metric formulas beyond separating existing Logical Request, Attempt, rejection, expiry, retry,
  and unmet Permit facts.
- Adding new public dataset formats or restoring retired internal adapters and recipes.
- Downloading or changing the model served by the local Ollama deployment.
- Production MySQL provisioning, schema administration, retention policy, or credentials management.

## Further Notes

- This specification remediates findings from the Standards/Spec review of the working tree based at
  commit `96df7cec9716f5cc8087f7aa622871c86dd31e26`.
- The canonical domain vocabulary is Logical Request, Attempt, Permit, Rejected Request, Deferred Request,
  Expired Request, Unmet Permit, and Post-process Execution.
- The Run manifest remains frozen before benchmark execution. Later exports and syncs append Post-process
  Executions and never mutate the Run manifest.
- Local Docker and the existing local Ollama service are explicitly authorized as final verification
  environments for this effort.
