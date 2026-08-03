# Benchmark Gap Review Remediation Specification

Status: resolved

## Problem Statement

The benchmark-gap implementation adds runtime resource acquisition, fixed-workload qualification,
steady-window projection, repetition aggregation, resume support, production-trace ingestion, and
client saturation diagnostics. The code-review fixed at
`b98611476473601413f55686df37bee070510656` found that several of those behaviours are unsafe,
incomplete, or inconsistent with their persisted facts.

A remote tokenizer revision is currently used as a filesystem path component without confinement,
so a malicious or malformed revision can escape the Runtime Artifact Cache and make replacement
cleanup delete user data. The cache also ignores `trust_remote_code`, and the ModelScope downloader
can record a mutable requested alias as if it were an immutable resolved revision.

The application contacts the target model and diagnostics endpoints before exact fixed-workload
cardinality is known. Warmup and measured events use one timestamp origin while projection treats the
measured phase as beginning at zero, which can clip measured occupancy and invalidate steady and
capacity conclusions. Resume skips completed Trials but returns only newly executed Trials, leaving
CLI reporting and exit status incomplete or broken for a fully completed Run.

Repetition qualification is point-level while aggregation silently accepts fewer samples for an
individual metric. Point-level median, MAD, and confidence interval facts are not exposed in the
normal reports. FD utilization is sampled before measured execution rather than over it, so the
client-health gate cannot detect a measured-phase FD peak.

These defects can produce destructive cleanup, contact a target for a Run that should have been
rejected locally, or present an invalid capacity/sweep point as trustworthy. The remediation must
preserve bounded memory, deterministic selection, prepared-data immutability, versioned metric facts,
and the current production-trace secret-safety boundary.

## Solution

Harden Runtime Artifact Cache identity and confinement, and require every Hub downloader to either
resolve an immutable revision or fail explicitly. Reorder Run preparation so exact initial
fixed-workload supply is validated before target-model, diagnostics, or MySQL connectivity calls.
Persist an authoritative measured-phase interval and use it consistently for occupancy, steady
projection, throughput denominators, and reprojection.

Make resume return a complete persisted Run view even when no new Trial executes. Qualify each
repetition metric using its own valid sample count, persist that count and unavailable reason, and
make point-level robust statistics the primary sweep result in console and HTML reports. Measure
bounded client resource high-water marks throughout the measured phase, and use the observed FD peak
rather than the pre-run baseline in client-health qualification.

Production-trace header values remain excluded from prepared data, result facts, logs, and replay.
That deliberate safety policy supersedes the earlier full per-request header replay requirement for
this remediation.

## User Stories

1. As a benchmark operator, I want a remote revision treated as opaque input, so that it cannot select a filesystem path outside the Runtime Artifact Cache.
2. As a benchmark operator, I want failed downloads to clean up only directories created by that download attempt, so that unrelated cache entries and user data are preserved.
3. As a security reviewer, I want all replacement and cleanup targets proven to be descendants of the configured cache root, so that path traversal cannot become destructive.
4. As a benchmark operator, I want revision strings containing slashes to remain usable when valid for a Hub, so that safe path handling does not unnecessarily reject legitimate refs.
5. As a benchmark operator, I want cache identity to include the Hub, repository, requested revision, resolved revision, content hash, trust policy, and acquisition policy version, so that incompatible artifacts are never reused.
6. As a benchmark operator, I want changing `trust_remote_code` to produce a distinct cache identity, so that a restricted Run cannot reuse files acquired under a more permissive policy.
7. As a benchmark operator, I want a mutable Hub alias resolved to an immutable native revision, so that a later Run can prove which remote snapshot it used.
8. As a benchmark operator, I want ModelScope resolution to fail when immutability cannot be established, so that `master` is never mislabeled as a resolved commit.
9. As a benchmark operator, I want HuggingFace and ModelScope manifests to use the same requested-versus-resolved revision semantics, so that result provenance is comparable across Hub Priority Policies.
10. As a benchmark operator, I want every Hub failure to name its Hub, repository, requested revision, and failing stage, so that an unavailable source is immediately diagnosable.
11. As a benchmark operator, I want content hash verification on both new downloads and cache reuse, so that an immutable revision alone cannot hide local corruption.
12. As a benchmark operator, I want initial fixed-concurrency supply validated before the target receives any request, so that an impossible Trial is rejected locally.
13. As a benchmark operator, I want initial fixed-active-sessions supply validated before the target receives any request, so that session concurrency is not misrepresented from the first instant.
14. As a benchmark operator, I want fixed sweep and repetition demand included in preparation-time cardinality, so that every planned Trial has a valid allocation before execution begins.
15. As a benchmark operator, I want warmup demand included in initial supply validation, so that warmup cannot consume units required by measured execution.
16. As a benchmark operator, I want runtime Hub acquisition allowed during preparation when a configured resource is absent, so that resource download remains compatible with pre-target cardinality validation.
17. As a benchmark operator, I want target-model, diagnostics, and MySQL connectivity calls delayed until preparation and exact allocation succeed, so that target-side effects occur only for a runnable Run.
18. As a benchmark operator, I want a cardinality failure to report eligible, warmup, measured, and required unit counts, so that I can correct the dataset or workload configuration.
19. As a benchmark operator, I want tail underfill retained in overall facts, so that the complete execution remains auditable.
20. As a capacity analyst, I want tail underfill excluded from the steady interval, so that a finite dataset tail does not depress the steady result.
21. As a capacity analyst, I want the measured phase to have an authoritative persisted start and end, so that warmup duration cannot shift occupancy calculations.
22. As a capacity analyst, I want occupancy and Little's-Law concurrency clipped to the same measured interval, so that configured and observed concurrency are comparable.
23. As a report consumer, I want overall and steady denominators derived from explicit phase boundaries, so that throughput values are reproducible from persisted facts.
24. As a benchmark operator, I want a Run with no valid steady interval to remain visible but be disqualified as a capacity or sweep point, so that incomplete evidence is not presented as capacity.
25. As a benchmark operator, I want reprojection to use the same persisted measured boundaries as the original projection, so that formula upgrades do not reinterpret warmup time as measured time.
26. As a benchmark operator, I want resume to skip already completed Trials without sending their requests again, so that repeated execution does not contaminate the Run.
27. As a benchmark operator, I want resume to return every Trial in the persisted Run, so that callers receive a complete result rather than only newly executed work.
28. As a CLI user, I want a fully completed resume to finish without indexing an empty result, so that rerunning the command is safe.
29. As a CLI user, I want exit status to reflect all persisted Trials, so that a prior failure or disqualification is not hidden by resume.
30. As a report consumer, I want reporters and exporters to read the complete persisted Run, so that resumed and fresh Runs have identical output semantics.
31. As a benchmark operator, I want an existing incomplete Trial handled by an explicit resume policy, so that facts are never silently overwritten.
32. As a benchmark operator, I want resume identity checked against workload, selection, prepared snapshot, plugins, resource identities, and formula policy, so that incompatible Runs cannot be combined.
33. As a benchmark operator, I want volatile clocks and redacted credentials excluded from comparability identity unless they change workload semantics, so that safe credential rotation does not invalidate reproducible work.
34. As a capacity analyst, I want the configured minimum valid repetitions enforced separately for every reported metric, so that a one-sample median is never presented as a robust estimate.
35. As a capacity analyst, I want each point-level metric to persist its valid sample count, expected count, and missing count, so that statistical evidence is auditable.
36. As a capacity analyst, I want a metric with insufficient valid samples marked unavailable with a reason, so that absence is not represented as zero or as a qualified value.
37. As a capacity analyst, I want median to be the primary repetition value, so that isolated noisy Trials do not dominate capacity comparisons.
38. As a capacity analyst, I want MAD and a deterministic confidence interval alongside the median, so that point stability and uncertainty are visible.
39. As a capacity analyst, I want failed, unsteady, or client-unhealthy repetitions excluded from robust metric samples, so that invalid Trials cannot qualify a point.
40. As a report consumer, I want console and HTML sweep summaries to show point-level robust statistics, so that I do not need to query SQLite manually.
41. As a report consumer, I want individual Trial facts to remain available below the point summary, so that robust aggregation does not erase diagnostic evidence.
42. As a benchmark operator, I want point qualification to state whether failure came from insufficient repetitions, unavailable steady windows, client saturation, or a missing metric, so that reruns are actionable.
43. As a benchmark operator, I want process FD utilization sampled throughout measured execution, so that transient client saturation is detected.
44. As a benchmark operator, I want baseline, final, and peak FD observations distinguished, so that normal idle descriptors are not confused with load-induced growth.
45. As a benchmark operator, I want connector acquisition waits, pool utilization, socket availability, feed starvation, event-loop lag, CPU, memory, and result-queue pressure reported together, so that the client bottleneck can be separated from the server bottleneck.
46. As a benchmark operator, I want unavailable platform diagnostics represented with a reason, so that unsupported FD APIs are not interpreted as healthy zero utilization.
47. As a performance engineer, I want resource sampling overhead bounded independently of request count, so that diagnostics do not become the bottleneck they measure.
48. As a performance engineer, I want only bounded summaries persisted by default, so that a long high-concurrency Trial does not create an unbounded diagnostic time series.
49. As a capacity analyst, I want a configured client-health threshold to evaluate the measured peak, so that a saturated client cannot produce a valid capacity point.
50. As a security reviewer, I want production-trace header values excluded from prepared data and result facts, so that tenant secrets and credentials are not persisted.
51. As a benchmark operator, I want actual authentication and tenant headers supplied through explicit target configuration, so that replay never trusts captured request credentials.
52. As a maintainer, I want documentation to distinguish implemented behaviour, deferred extensions, and unsupported behaviour, so that the benchmark-gap analysis does not claim false completion.

## Implementation Decisions

- Runtime resource revisions are opaque identifiers. Raw revision text is never used as an absolute or relative cache path; a stable digest or equivalent encoded namespace identifies the requested revision on disk.
- Every filesystem mutation in the resource resolver performs a resolved-path descendant check against the configured Runtime Artifact Cache. Cleanup is limited to an attempt-owned temporary directory or a validated destination under that root.
- Resource publication remains atomic: acquire into a bounded temporary location, validate the resolved revision and content hash, write the manifest, then atomically publish the completed artifact.
- Runtime Artifact Cache identity includes Hub, repository identity, requested revision, immutable resolved revision, content SHA-256, `trust_remote_code`, file-selection policy, and resolver policy version. Cache reuse verifies the complete identity and content.
- A downloader returns separate requested and resolved revisions. It may accept an already immutable requested revision, but it must not report a mutable alias as resolved merely because the download succeeded.
- When a Hub cannot provide immutable revision evidence, acquisition fails explicitly. Falling through the configured Hub Priority Policy remains allowed, and the final error preserves each Hub/stage failure.
- Resource acquisition and prepared-dataset construction occur before target-service preflight. Hub traffic explicitly configured for missing resources is preparation traffic and is not treated as target benchmark traffic.
- Exact Eligible Unit allocation is completed before model endpoint, server-diagnostics endpoint, or remote-result connectivity probes. Failure leaves no Run or Trial execution fact that suggests traffic was attempted.
- Fixed concurrency and fixed active sessions require enough initial independent units or Sessions to reach their configured target. Sweep repetitions and warmup reservations are included in required supply.
- Dataset exhaustion after a valid measured phase starts remains an overall execution fact. Underfilled tail time is excluded from the occupancy-derived steady interval and cannot qualify a capacity/sweep point.
- The measured phase has an authoritative monotonic start and end persisted as canonical Trial facts. Warmup uses the same Trial clock but cannot redefine measured zero.
- Projection, occupancy, Little's-Law concurrency, steady quality, throughput denominators, and reprojection all consume the persisted measured interval. Activity bounds may describe observed work but cannot replace the authoritative Trial denominator.
- Result schema and formula changes follow ADR-0003. If the current canonical schema cannot represent authoritative measured boundaries or per-metric sample evidence, introduce a new exact writable schema version, reject incompatible non-empty databases, preserve raw facts, and update schema documentation. Do not add an implicit in-place migration.
- Resume treats completed Trial facts as immutable. Completed Trials are not executed again; existing incomplete or failed facts are never overwritten silently.
- `ApplicationResult` represents the complete persisted Run. Reporters, exporters, progress finalization, and exit-code evaluation consume that complete view rather than the subset executed in the current process.
- Resume comparability is derived from stable execution identity: prepared snapshot, selection/allocation, workload, seed, plugin bindings, resource identities, projection policy, and relevant target semantics. Volatile runtime fields are excluded. Secrets remain redacted and are never written merely to strengthen identity.
- Repetition qualification is both point-level and metric-level. A point may have enough valid Trials while an individual metric remains unavailable because fewer than `min_valid_repetitions` valid samples contain that metric.
- Each point-level metric persists median, MAD, deterministic confidence interval, valid sample count, expected sample count, missing sample count, formula version, and an unavailable reason when applicable.
- Robust statistics use deterministic ordering and deterministic randomness where resampling is required. Their identity is tied to Run, sweep point, metric, seed, and formula version.
- Median is the primary point value in console and HTML sweep summaries. Individual Trial rows remain available for diagnosis and audit.
- Client-resource observation is a measured-phase lifecycle component with bounded state. It records summary high-water marks rather than retaining a sample per request or an unbounded time series.
- FD health uses measured baseline, final, and peak values, with peak utilization driving the configured threshold. Unsupported platform observations are unavailable with a reason, never zero-filled.
- Connector and socket diagnostics remain isolated behind the transport diagnostics interface. Version-sensitive transport internals must not leak into projection or reporting contracts; unsupported connector details degrade to explicit unavailable facts.
- Client-health qualification combines event-loop lag, dispatch lag, process CPU, RSS, FD peak, connector utilization and wait, result-queue high-water mark, and feed starvation. It does not infer server saturation from client saturation.
- Production-trace header values remain intentionally discarded during preparation and are never replayed. Header names and keyed digests may be retained for identity/audit, while actual authentication and tenant routing come from explicit target configuration.
- Documentation reports a capability as complete only after its acceptance tests pass. Deferred production-trace formats, dynamic headers, and route assignment remain named limitations.

## Testing Decisions

- The primary acceptance seam is the Application/CLI boundary: construct a complete strict configuration, run against a local counting HTTP service and temporary prepared/result stores, then assert externally visible traffic, persisted facts, reports, and exit status.
- Application acceptance tests prove that an insufficient fixed-concurrency or fixed-active-sessions Run makes zero target-model, diagnostics, and MySQL probe calls. The error includes eligible, warmup, measured, and required counts.
- Application acceptance tests include warmup followed by measured execution and assert that persisted measured boundaries, occupancy, steady duration, overall duration, and Little's-Law concurrency share the correct clock interval.
- Resume acceptance tests cover interruption after one completed repetition, partial completion, and a fully completed Run. They assert no duplicate target traffic, a complete returned Run view, stable reports, and correct exit status.
- Repetition acceptance tests create valid Trials with deliberately asymmetric metric availability. A metric below its own sample minimum is unavailable even when the sweep point has enough valid Trials.
- Report acceptance tests assert that median is the displayed point value, MAD/CI/sample counts are visible, and individual repetition facts remain accessible.
- Client-health acceptance tests use a deterministic resource observer at the measured lifecycle boundary. A high mid-Trial FD sample followed by a low final sample must still disqualify the point through the recorded peak.
- The secondary acceptance seam is resource preparation: resolve dataset/tokenizer configuration through the existing preparation service with fake Hub downloaders and a temporary Runtime Artifact Cache, then inspect only the published artifact and manifest.
- Resource safety tests use revisions containing absolute paths, parent traversal, slashes, Unicode/control edge cases, and long values. Sentinel files outside the cache root must remain unchanged after success and failure paths.
- Cache tests vary `trust_remote_code`, requested revision, resolved revision, Hub order, file policy, and content while holding the other inputs constant. Reuse occurs only for exact identity matches.
- Hub tests distinguish a mutable alias from an immutable resolved revision. A fake ModelScope response that cannot prove immutability must fail or fall through rather than recording the alias as resolved.
- Failure tests assert precise Hub/repository/revision/stage diagnostics without exposing credentials, private tokenizer content, prompt bodies, or production-trace header values.
- Narrow unit tests may supplement acceptance coverage for deterministic robust formulas, path-confinement primitives, and bounded high-water aggregation. They do not replace the two public seams.
- Existing application integration tests, tokenizer repository tests, result projection tests, repetition tests, report tests, client-health tests, and architecture boundary tests are the prior art to extend.
- Verification includes lock validation, Ruff, compileall, focused tests, the full non-E2E suite, architecture/code-size gates, schema export consistency, and `git diff --check`.
- Docker, real-model, external Hub, MySQL, and large-data memory tests remain explicit environment-dependent gates. When not run, the final implementation report states that limitation instead of claiming full verification.

## Out of Scope

- Replaying captured per-request production-trace header values.
- Persisting production-trace credentials, cookies, tenant secrets, prompt bodies, response bodies, raw responses, or private tokenizer content.
- Parquet production-trace ingestion, dynamic request headers, LoRA/endpoint route assignment, and production-trace router policy.
- SWE-Smith dataset compatibility.
- Automatic region detection or implicit switching between ModelScope and HuggingFace.
- Bundling newly downloaded public datasets or tokenizers into wheel, Docker, or Helm artifacts.
- Building a second load engine, bypassing prepared/selection lifecycle, or dynamically replacing plugins during a Trial.
- Distributed load generation or server-side saturation inference beyond configured diagnostics plugins.
- Historical result-database in-place migration. Any required schema evolution follows ADR-0003 as a new exact writable schema with explicit compatibility handling.
- Retaining unbounded FD/socket/connector time series or one diagnostic sample per Logical Request.
- Changing the existing policy that a valid Trial tail remains in overall statistics while being excluded from steady qualification.

## Further Notes

- This specification remediates findings from the Standards and Spec axes of the code review. It does not reopen benchmark capabilities that were already explicitly deferred.
- ADR-0004 remains authoritative for Bundled Resources, Runtime Artifact Cache, Hub Priority Policy, immutable revision evidence, and content integrity.
- ADR-0003 remains authoritative for canonical result schema, formula versions, raw fact preservation, and reprojection.
- The prior `.scratch/review-remediation/` effort is a separate completed architecture-remediation specification. Tickets for this work must use this specification's directory and declare blocking edges explicitly.
- The destructive revision-path finding is the first implementation priority. Remote tokenizer acquisition should not be exercised with untrusted revision input until that ticket is complete.
- No implementation item should be marked complete solely because it imports or passes a narrow unit test. Completion requires the relevant public-seam acceptance evidence and aligned current documentation.
