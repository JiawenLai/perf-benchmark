# Request-Level Response Cancellation

Status: ready-for-agent
Type: task

## Problem Statement

Benchmark operators need to reproduce production behavior where an individual user abandons a model request
after the request has been sent and, often, after seeing part of a streamed response. The current benchmark can
cancel Attempts as part of Trial, drain, or external lifecycle handling, but it does not let a Workload Activation
model deterministic or distributed user cancellations at the response level. It also lacks one consistent way to
count decoded response chunks, propagate a request-only cancellation to the target, retry a cancelled Logical
Request, and report cancellation without corrupting service-error or complete-response performance metrics.

## Solution

Add a Workload-owned Response Stream Cancellation Policy that applies independently to every Attempt in the
configured Workload Activation, including warmup and retries. A policy may configure an Output Chunk threshold, a
request-execution-time threshold, or both. Each enabled threshold is sampled once per Attempt from the unified,
seeded, bounded Distribution contract. The first satisfied threshold cancels only that Attempt; the response
completion lifecycle wins over a same-timestamp cancellation operation, and a same-timestamp chunk/time collision
is attributed to chunk.

Streaming requests support chunk and time thresholds. Non-streaming requests support time only; configuring a
chunk threshold for a non-streaming request fails preflight. Time starts when the Attempt is handed to the
Transport Runtime for both request types. A chunk threshold counts protocol-decoded non-empty TextDelta and
ToolCallDelta output units, records the threshold chunk, and then cancels before the next chunk. Cancellation is
propagated best-effort to the upstream request while preserving other in-flight requests and shared client state.

Cancellation remains an Attempt outcome with reason `response-stream-policy`. It enters the unified Logical
Request Request Retry policy. A retry keeps the Logical Request identity, creates a new Attempt identity, and
resamples all Attempt-scoped cancellation thresholds. The old `retry-turn` configuration and terminology are
removed; independent requests and Session Turn requests use the same request-level retry contract.

Persisted Attempt facts include the cancellation reason, trigger dimension, sampled thresholds, observed chunk
count, elapsed execution time, retry relation, and propagation mode. Cancellation is counted as offered/admitted/
Attempt activity but not as success or service error. It has separate cancellation metrics; complete-response
latency, throughput, and goodput projections exclude cancelled Attempts, while pre-cancellation observations remain
available as facts.

## User Stories

1. As a benchmark operator, I want to configure cancellation on a Workload Activation, so that every request in that workload models the same user-abandonment behavior.
2. As a benchmark operator, I want to omit cancellation configuration, so that existing workloads never cancel implicitly.
3. As a benchmark operator, I want an empty cancellation object to fail validation, so that an apparently enabled but ineffective policy cannot hide a configuration mistake.
4. As a benchmark operator, I want to cancel after a fixed number of decoded output chunks, so that I can model a user leaving after seeing a predictable response prefix.
5. As a benchmark operator, I want to cancel after a fixed elapsed request time, so that I can model a user abandoning a request after a known wait.
6. As a benchmark operator, I want chunk and time thresholds to compete, so that the first realistic user-abandonment condition ends the request.
7. As a benchmark operator, I want chunk and time thresholds to be independently optional, so that I can model chunk-driven, time-driven, or combined behavior.
8. As a benchmark operator, I want one distribution vocabulary for chunk counts and durations, so that dataset generation, think time, and cancellation use consistent configuration semantics.
9. As a benchmark operator, I want constant, uniform, normal, lognormal, exponential, Poisson, Zipf, weighted, and mixture distributions, so that I can represent fixed behavior, variability, and long tails.
10. As a benchmark operator, I want bounded random distributions, so that a sampled cancellation threshold cannot exceed the experiment's declared limits unexpectedly.
11. As a benchmark operator, I want duration parameters to carry explicit units, so that `ms`, `s`, and other scales cannot be confused.
12. As a benchmark operator, I want lognormal mean and standard deviation expressed in final-value units, so that I do not need to understand implementation-specific log-space parameters.
13. As a benchmark operator, I want positive chunk and time thresholds enforced, so that zero or negative values cannot cancel every request before useful work occurs.
14. As a benchmark operator, I want continuous chunk distributions converted with half-up rounding, so that `.5` thresholds behave predictably.
15. As a benchmark operator, I want cancellation thresholds sampled once per Attempt, so that one request does not move its target threshold while streaming.
16. As a benchmark operator, I want retries to resample cancellation thresholds, so that each newly sent Attempt represents a fresh user interaction.
17. As a benchmark operator, I want cancellation to apply to warmup, so that warmup uses the same transport and user-behavior lifecycle as measured execution.
18. As a benchmark operator, I want independent requests and Session Turns to share one retry contract, so that cancellation does not behave differently by workload mode.
19. As a benchmark operator, I want a cancelled Attempt to retry only when the configured Request Retry policy allows it, so that cancellation does not introduce an unrequested retry loop.
20. As a benchmark operator, I want a retry sequence to preserve Logical Request identity, so that reports distinguish one logical user request from its multiple Attempts.
21. As a benchmark operator, I want the Nth output chunk recorded before cancellation, so that the observed response prefix remains auditable.
22. As a benchmark operator, I want ToolCallDelta output to count as an Output Chunk, so that tool-using streaming responses follow the same user-observation model as text responses.
23. As a benchmark operator, I want empty content, roles, metadata, usage, and stream-control events excluded from chunk counts, so that only visible output progress controls chunk cancellation.
24. As a benchmark operator, I want non-streaming requests to support time cancellation, so that cancellation simulation is not limited to streaming APIs.
25. As a benchmark operator, I want non-streaming chunk configuration to fail preflight, so that unsupported behavior is reported before network execution.
26. As a benchmark operator, I want a streaming protocol without standard Output Chunk capability to reject chunk cancellation in preflight, so that the policy cannot silently degrade to raw frames.
27. As a benchmark operator, I want time cancellation to begin when the Attempt enters the Transport Runtime, so that admission and scheduler waiting are not treated as user wait time.
28. As a benchmark operator, I want response completion to win over a same-time cancellation operation, so that a fully completed response is never relabeled as user abandonment.
29. As a benchmark operator, I want a same-time chunk/time collision attributed to chunk, so that lifecycle output events take precedence over timer operations.
30. As a benchmark operator, I want cancellation to stop only the selected request, so that concurrent requests continue unaffected.
31. As a benchmark operator, I want cancellation propagated to the upstream service, so that the target can observe client disconnect or stream reset like a production service would.
32. As a benchmark operator, I want the propagation mechanism recorded, so that stream reset, connection close, and local-only behavior are distinguishable.
33. As a benchmark operator, I want a propagation failure to remain a cancellation with a diagnostic, so that local user behavior is not relabeled as a service failure.
34. As a benchmark operator, I want cancellation facts to include the configured and sampled thresholds, so that a run can be reproduced and explained after execution.
35. As a benchmark operator, I want cancellation facts to include observed chunk count and elapsed time, so that trigger behavior can be audited without persisting response payloads.
36. As a benchmark operator, I want cancellation to have its own rate and count metrics, so that user abandonment is visible without inflating service error rate.
37. As a benchmark operator, I want cancelled Attempts excluded from complete-response E2E, TPOT, output throughput, and goodput, so that partial responses do not look like successful completions.
38. As a benchmark operator, I want a Logical Request that eventually succeeds after cancelled retries counted as successful once, so that headline request totals remain logical rather than Attempt-based.
39. As a benchmark operator, I want failed and cancelled Attempts retained in result facts even when a retry succeeds, so that operational history remains auditable.
40. As a reproducibility analyst, I want cancellation draws derived from Global Seed, Trial, Logical Request, Attempt, and threshold dimension, so that concurrency order does not change sampled thresholds.
41. As a reproducibility analyst, I want chunk and time draws isolated from one another, so that adding one condition does not perturb the other condition's samples.
42. As a reproducibility analyst, I want the normalized cancellation configuration frozen in provenance, so that result comparisons include the effective policy rather than only the source file.
43. As a protocol plugin author, I want to emit standard Output Chunk events, so that the Chassis can apply chunk cancellation without protocol-specific policy code.
44. As a protocol plugin author, I want to declare whether chunk events are available, so that unsupported cancellation combinations fail during capability validation.
45. As a transport maintainer, I want request cancellation to release response readers, observers, timers, and in-flight permits, so that repeated user cancellations do not leak resources.
46. As a transport maintainer, I want shared client and connection-pool state preserved for unaffected requests, so that request-level cancellation does not become Trial-level cancellation.
47. As a test author, I want to verify behavior through the complete LoadEngine trial seam, so that tests cover lifecycle, persistence, retry, and cleanup together.
48. As a test author, I want deterministic clock and Attempt executor controls, so that same-timestamp completion/cancellation races are reproducible.
49. As a maintainer, I want one canonical bounded Distribution implementation, so that dataset, think-time, and cancellation cannot drift in parameter names or sampling behavior.
50. As a maintainer, I want old duplicate distribution schemas and `retry-turn` removed, so that there is one public contract without compatibility ambiguity.

## Implementation Decisions

- The Workload Plugin owns the Response Stream Cancellation Policy. The Chassis and Transport Runtime execute it; Protocol Plugins only provide capability declarations and standard response events.
- The policy has no `mode`, `enabled`, or `probability` field. Configuration presence enables cancellation for the entire Workload Activation; absence disables it.
- `chunk` and `time` are sibling optional thresholds. At least one is required when `cancel` is present.
- `chunk` applies only to streaming requests and counts one protocol-decoded non-empty TextDelta or ToolCallDelta event once. Raw HTTP frames, empty deltas, roles, metadata, usage, and terminal control events do not count.
- `time` applies to streaming and non-streaming requests and starts at Attempt handoff to the Transport Runtime.
- Both thresholds are sampled once when an Attempt starts. The first satisfied threshold requests cancellation. A completed response wins over a same-timestamp cancellation; an unorderable chunk/time collision is attributed to chunk.
- The Nth chunk is consumed and recorded before cancellation. No subsequent chunk is awaited.
- Non-streaming `chunk` configuration and streaming protocols lacking the declared Output Chunk capability fail preflight. Time-only cancellation remains available where protocol execution supports request cancellation.
- The Transport Runtime cancels only the selected Attempt, releases all request-owned resources, and performs best-effort upstream propagation. It must not cancel shared clients or unrelated Attempts.
- Cancellation uses the existing RequestOutcome cancelled state with a distinct `response-stream-policy` reason and propagation diagnostics. It is never rewritten into timeout, service error, or success.
- Request Retry is Logical Request-scoped. It applies to independent requests and Session Turns, preserves Logical Request identity, creates a new Attempt identity, and resamples all Attempt-scoped cancellation thresholds. The old `retry-turn` public contract is deleted.
- The policy applies equally to warmup, measured execution, and every retry Attempt. There is no per-record metadata override or hidden opt-out.
- Persisted Attempt facts include reason, trigger (`chunk` or `time`), sampled thresholds, observed chunk count, elapsed time, propagation mode, and retry relation. The normalized policy is frozen in provenance.
- Cancellation contributes to offered, admitted, and Attempt activity, but not success or service error. It has separate cancellation metrics. Complete-response E2E, TPOT, output throughput, and goodput exclude cancelled Attempts; partial-output observations remain facts.
- All stochastic scalar configuration uses one canonical Distribution contract across generation, think time, and cancellation. Legacy duplicate field names, schemas, and aliases are deleted.
- Supported distributions are constant, uniform, normal, lognormal, exponential, poisson, zipf, weighted, and mixture. Non-constant distributions are explicitly bounded and sample their conditional distribution directly; they are not post-sample clamped.
- Duration parameters require explicit `ns`, `us`, `ms`, `s`, or `m` units and normalize to integer nanoseconds. Chunk values are positive integers; continuous chunk samples use half-up rounding and must remain at least one.
- Distribution parameters use final-value units. In particular, lognormal `mean` and `stddev` describe the final sampled value, not underlying log-space parameters.
- Random streams are deterministically derived from Global Seed, Trial, Logical Request, Attempt, and threshold dimension, isolating chunk and time draws from scheduling order and one another.
- Existing lifecycle invariants remain authoritative: one terminal Attempt result, one terminal Logical Request outcome after retries are exhausted, and lifecycle completion takes precedence over cancellation operations.

## Testing Decisions

- The primary behavioral seam is `LoadEngine.run_trial(...)` with injected deterministic clock, ID source, Attempt executor, event sink, and bounded cursor. Tests observe only Trial summaries, Attempt records, published events, and persisted facts.
- Contract tests cover fixed chunk, fixed time, combined first-trigger-wins, same-timestamp completion, same-timestamp chunk/time, first-chunk cancellation, cancellation before first output, non-stream time cancellation, retry, warmup, and cleanup.
- Protocol client tests cover standard Output Chunk emission for text and tool-call deltas, exclusion of empty/control events, stream completion ordering, and request-only upstream cancellation propagation.
- Distribution tests cover the single public schema, explicit duration parsing, positive/bounded validation, conditional bounded sampling, final-value lognormal parameters, deterministic keyed streams, and half-up chunk conversion.
- Result store and projection tests cover cancellation reason/trigger facts, sampled thresholds, propagation diagnostics, retry history, final Logical Request outcome, cancellation-specific metrics, and exclusion from complete-response metrics.
- Tests assert external behavior and lifecycle contracts, not queue, heap, task, timer-handle, RNG implementation, or connection-pool internals. Existing Attempt lifecycle, unified LoadEngine, protocol client, distribution, result store, and retry tests are the prior art.
- Capability validation tests cover non-stream chunk rejection, missing streaming Output Chunk capability, time-only acceptance, empty policy rejection, and invalid distribution configuration before network execution.
- Resource tests assert that one cancelled Attempt releases its reader, observer, timer, and permit while unrelated concurrent Attempts continue and the shared client remains usable.

## Out of Scope

- A per-request probability switch or request-row metadata override.
- A separate cancellation plugin, protocol-specific cancellation policy, or Trial-wide cancellation command.
- Cancelling before admission or before an Attempt is handed to the Transport Runtime.
- Treating raw HTTP/SSE frames or tokenizer token counts as Output Chunks.
- Retaining `mode`, `enabled`, `probability`, `retry-turn`, or legacy distribution aliases for compatibility.
- Changing request timeout semantics, Trial duration/drain cancellation semantics, or external Run cancellation semantics.
- Persisting response bodies, prompts, credentials, or other payload content merely to explain cancellation.
- Adding a new result database schema or changing unrelated metric formulas.
- Automatic server-side cancellation acknowledgement; propagation is best effort and observable.
- Independent per-protocol definitions of distribution parameters or chunk boundaries.

## Further Notes

- The domain glossary records Output Chunk, Response Stream Cancellation Policy, Workload Cancellation Scope, and Request Retry.
- ADRs record Logical Request-level retry and the single bounded Distribution contract.
- The local issue tracker is Markdown under `.scratch`; this file is the ready-for-agent specification for implementation tickets.
