# API Key Pool Selection Specification

Status: ready-for-agent
Triage: ready-for-agent

## Problem Statement

AI Gateway devices commonly expose more than one API key, but the benchmark currently reads only one
`PERF_TARGET_API_KEY`. This prevents operators from distributing load across gateway credentials, testing
weighted credential allocation, and using deterministic round-robin assignment. The current request-header
path also needs a precise contract for multiple keys, custom headers, retries, workers, and secret-safe
diagnostics.

## Solution

Add a Run-scoped API Key Set resolved at startup from either one environment variable or a comma-separated
environment variable. A Protocol Activation selects one API Key Slot for each logical request using either
`round-robin` or weighted `random`, then emits the selected value as `Authorization: Bearer <key>`.

The API Key Set, API Key Selection Policy, and API Key Weights are validated and frozen at Run start. Retries
retain the original slot. Static Extra Headers remain fully user-configurable and are applied to every request;
when a selected key exists, its generated Authorization value wins over a static Authorization header. When no
key exists, no generated Authorization header is added and a user-configured Authorization header is preserved.
Only API Key Slot usage counts are retained as diagnostics; key values and header values are never persisted.

## User Stories

1. As a benchmark operator, I want to provide one API key through the environment, so that existing single-credential gateways can be tested.
2. As a benchmark operator, I want to provide multiple API keys as comma-separated environment text, so that gateway credential load can be distributed without JSON quoting.
3. As a benchmark operator, I want whitespace around comma-separated keys to be ignored, so that readable shell configuration works reliably.
4. As a benchmark operator, I want single-key and multi-key environment variables to be mutually exclusive, so that the active credential set is unambiguous.
5. As a benchmark operator, I want empty entries to fail before network I/O, so that malformed credential configuration cannot produce misleading results.
6. As a benchmark operator, I want duplicate keys to fail rather than be silently deduplicated, so that a credential cannot accidentally receive extra traffic share.
7. As a security-conscious operator, I want key values, header values, and reversible fingerprints excluded from logs, provenance, result databases, and reports, so that benchmark execution does not leak credentials.
8. As a benchmark operator, I want to choose `round-robin` in the Protocol Activation, so that keys receive predictable sequential allocation.
9. As a benchmark operator, I want round-robin assignment to begin at logical request ordinal zero for each Run and Protocol instance, so that separate Runs are independent and reproducible.
10. As a benchmark operator, I want to choose weighted `random`, so that keys can receive deliberately different request shares.
11. As a benchmark operator, I want to configure weights in YAML rather than environment variables, so that secret input and traffic policy remain separate.
12. As a benchmark operator, I want omitted random weights to default to one per key, so that equal random distribution requires no extra configuration.
13. As a benchmark operator, I want positive finite integer and floating-point weights, so that proportional allocation can express both simple and fine-grained shares.
14. As a reproducibility auditor, I want random assignment derived from the Run Seed and stable logical request identity, so that concurrency order cannot change the result.
15. As a benchmark operator, I want every retry attempt to reuse its original key, so that retry behavior does not become hidden credential failover.
16. As a benchmark operator, I want key selection configuration frozen at Run start, so that environment or configuration changes during execution cannot alter a measurement.
17. As a multi-worker operator, I want all workers to use one frozen API Key Set and global logical request ordering, so that workers do not create inconsistent local rotation behavior.
18. As a gateway operator, I want arbitrary static custom headers, including credential-related names, so that nonstandard gateway contracts remain possible.
19. As a gateway operator, I want a selected API key to override a static Authorization header, so that enabling the key selector has a deterministic effect.
20. As a gateway operator, I want a no-Key Run to preserve my static Authorization header, so that custom authentication remains possible when the benchmark does not manage keys.
21. As a benchmark operator, I want invalid strategy/weight combinations to fail at startup, so that weights cannot be silently ignored by round-robin.
22. As a benchmark operator, I want to run without either API key variable, so that unauthenticated gateways remain supported.
23. As a benchmark operator, I want diagnostics to count actual attempts by API Key Slot, so that I can verify allocation without seeing secrets.
24. As a benchmark operator, I want failed and retried attempts counted against their selected slot, so that usage diagnostics reflect actual outbound traffic.
25. As a benchmark operator, I want cancelled, expired, or rejected requests that were never sent excluded from slot counts, so that diagnostics represent wire activity.
26. As a benchmark maintainer, I want the existing protocol request-header seam to own final header precedence, so that authentication behavior is consistent across supported protocols.

## Implementation Decisions

- The API Key Set is resolved at Run startup from `PERF_TARGET_API_KEY` or `PERF_TARGET_API_KEYS`; exactly one may be present. The list form is comma-separated, trims surrounding whitespace per item, rejects empty items and duplicates, and rejects carriage returns, line feeds, and other control characters. Keys are not length- or character-set-restricted beyond those safety checks.
- Neither environment variable means no managed API Key Set and no generated Authorization header. An explicit key strategy or weights without any key is invalid.
- The Protocol Activation owns `api_key_strategy` and `api_key_weights`. Strategy values are exactly `round-robin` and `random`; the default is `round-robin`. `api_key_weights` is forbidden for round-robin, must match the resolved key count, and contains only positive finite numbers. Random weights are normalized by their total.
- The resolved API Key Set, strategy, weights, and selection state are frozen once per Run and shared by all workers. A later environment or YAML change affects only a future Run.
- Round-robin selects by global logical request ordinal modulo the API Key Set size, starting at zero separately for each Run and Protocol instance. Retries retain their original assignment.
- Random selection uses the existing Run Seed and stable logical request identity to derive an isolated random stream. Sampling uses cumulative weight intervals over `[0, total_weight)`, preserving stable key order and independence from concurrency scheduling.
- Selection is request allocation only. It does not perform health checks, key quarantine, circuit breaking, failover, or retry-time reselection. Every attempt for a logical request has API Key Retry Affinity.
- Static Extra Headers remain fully user-configurable in the Protocol Activation and are applied to each request. Header names are treated case-insensitively for collision handling. With a selected key, generated Bearer Authorization overrides static Authorization. With no selected key, static Authorization is preserved.
- The existing request-header Middleware is the primary integration seam. Run assembly supplies the frozen selector; the Middleware applies static headers, selected Authorization, content type, and request identity without exposing secrets in manifests.
- Runtime diagnostics record only API Key Slot ordinal and actual sent-attempt counts. They do not record key values, header values, or reversible fingerprints. Counts are excluded from performance metric calculations.
- Existing single-key configuration semantics are replaced by the new mutually exclusive input contract. No compatibility alias, migration layer, silent fallback, or `robin` strategy alias is added.
- Documentation must show both environment forms, YAML strategy/weight configuration, validation failures, header precedence, and secret-handling behavior.

## Testing Decisions

- Tests assert externally visible configuration, request, lifecycle, and diagnostic behavior rather than private implementation details. The highest-value integration seam constructs real protocol requests through the existing request-header Middleware and verifies final headers.
- Run-start tests cover single-value input, comma-separated input with whitespace, absent credentials, mutual exclusion, empty entries, duplicate values, control characters, explicit strategy without keys, and frozen configuration shared across workers.
- Selector tests cover round-robin order and Run reset, Protocol-instance isolation, weighted random distribution, omitted weights, positive floating-point weights, invalid weights, stable-seed reproducibility, concurrency-order independence, and retry affinity.
- Protocol integration tests cover generated Bearer Authorization, static Authorization precedence with and without managed keys, arbitrary custom headers, case-insensitive collisions, and absence of generated Authorization in no-Key mode.
- Attempt lifecycle tests cover counts for successful attempts, failed attempts, retries, and exclusion of never-sent cancellations/expirations/rejections.
- Secret-safety tests follow existing provenance, manifest, result, and logging tests: key values and header values must not appear, while header names and API Key Slot counts may appear.
- CLI/configuration tests follow existing strict Pydantic and environment-error tests and verify failures happen before target I/O with non-secret slot-oriented diagnostics.
- Repeat-Run tests verify each Run starts round-robin at zero and random selection is derived anew from that Run's Seed and stable request identity.

## Out of Scope

- Per-key custom headers or credential profiles.
- Automatic key health scoring, failover, quarantine, circuit breaking, or cooldown.
- Dynamic key discovery, remote secret managers, key rotation services, or hot reload during a Run.
- JSON-array environment syntax, a separate weights environment variable, or comma-containing key values.
- Persisting API keys, header values, fingerprints, or per-key identity labels.
- Changing workload arrival, Session scheduling, retry count, retry backoff, or target protocol wire formats beyond Authorization injection.
- Keeping the old single-variable behavior as a compatibility alias separate from the new mutually exclusive contract.

## Further Notes

The domain glossary now defines API Key Set, API Key Selection Policy, API Key Slot, API Key Weight, API Key Retry
Affinity, and Static Extra Headers. The feature should be implemented as one minimal end-to-end path through Run
configuration, selector state, and request-header Middleware before adding presentation/reporting details. Any
future failover behavior should be a separate decision because it would change retry semantics and benchmark
interpretation.
