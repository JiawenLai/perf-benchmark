# Tool Self-Observation Surfacing

Status: ready-for-agent
Triage: ready-for-agent

## Problem Statement

作为压测操作者，我在 `perf-benchmark run` 时看不到压测工具自己是否已经打满：进程 RSS、CPU、文件描述符、event-loop / dispatch lag、当前打流并发、feed starvation、连接池压力、以及 `client_healthy`。这些量 Chassis 已经在采样，并在 Trial 结束写入 diagnostics，但 headless 进度条只显示完成/成功/失败/rate，Host Telemetry 的 Prometheus sink 也没有接到正在跑的 collector。我无法在负载进行中判断是被测服务慢，还是客户端自己成为瓶颈。

我需要的是工具自观测的 Online Observation，不是新的正式性能口径，也不是对 Nsight 或被测服务 Prometheus 的专项剖析。

## Solution

在 measured Load Execution 期间，把已经存在的 Client Health、Host Telemetry 和 Runtime in-flight 观察打到两个现有露出面，且不新增结果权威：

1. Headless `run` 的 Rich 进度：在现有 done/succeeded/failed/rate 之外增加一行（或等价字段）实时工具观察。
2. 已有 `PrometheusTelemetrySink` 接到 Host Telemetry collector，使同一次 measured Trial 的样本可以按 run/trial 标签渲染为 exposition 文本。

采样继续发生在负载循环之外。正式 Console 报告、HTML/CSV/XLSX 和 Result Projection 公式不增加 RSS/CPU/lag 等工具指标。Trial 结束时的 `client_healthy` 资格判定保持现有 Client Health 规则。Web 和未来 TUI 只消费同一份 Online Observation，本 spec 不实现它们。

## User Stories

1. As a benchmark operator, I want to see the load-generator process RSS while a measured Trial is running, so that I can tell whether the client is swapping or growing without waiting for Trial end.
2. As a benchmark operator, I want to see process CPU utilization while a measured Trial is running, so that I can tell whether the Chassis event loop is saturating the client CPU.
3. As a benchmark operator, I want to see file-descriptor utilization while a measured Trial is running, so that I can catch FD exhaustion before the Trial fails opaquely.
4. As a benchmark operator, I want to see event-loop lag while a measured Trial is running, so that I can tell whether scheduling delay is on the client.
5. As a benchmark operator, I want to see dispatch lag while a measured Trial is running, so that I can tell whether Attempts are waiting after admission.
6. As a benchmark operator, I want to see current in-flight Attempts versus the frozen max-in-flight bound, so that I can see 打流并发 as client occupancy rather than as a target-service queue.
7. As a benchmark operator, I want to see feed starvation while a measured Trial is running, so that I can tell whether the Prepared Workload feed cannot keep up with admission.
8. As a benchmark operator, I want to see connector-pool utilization and connection-acquisition wait, so that I can tell whether the HTTP pool is the client bottleneck.
9. As a benchmark operator, I want to see `client_healthy` and the failing check names while a measured Trial is running, so that I can react before the Trial is qualified as unhealthy only in the final projection.
10. As a benchmark operator, I want unavailable observations shown as unavailable with a reason, so that a missing cgroup limit or FD count is not displayed as zero.
11. As a benchmark operator, I want the live line to keep existing request/session progress, so that tool health does not replace throughput progress.
12. As a benchmark operator, I want the live observation to refresh on the same cadence as the current headless progress poll, so that I do not need a second watcher process.
13. As a benchmark operator, I want non-TTY runs to remain non-interactive, so that CI logs do not start a full-screen TUI.
14. As a benchmark operator, I want warmup to remain distinguishable from measured observation, so that warmup client pressure is not mistaken for measured-load client pressure.
15. As a benchmark operator, I want each Trial to reset the live observation identity, so that a sweep point cannot display the previous Trial’s RSS or in-flight.
16. As a benchmark operator, I want observation to stop when the Trial is cancelled or drained, so that a cancelled Run does not leave a sampler or sink running.
17. As a Host maintainer, I want Host Telemetry sampling to stay off the Load Engine hot path, so that observing the client cannot inflate Attempt timings.
18. As a Host maintainer, I want the existing Host Telemetry collector to receive the existing Prometheus sink during measured Load Execution, so that samples are not collected into an unused collector.
19. As a Host maintainer, I want Prometheus exposition labels to include run identity and trial identity, so that concurrent or sequential Trials are not mixed in one unlabeled series.
20. As a Host maintainer, I want the sink to remain bounded and to record drops, so that a slow exposition consumer cannot back-pressure admission.
21. As a Host maintainer, I want sampler provenance retained, so that an auditor can see which host sampler and GPU tool version produced the samples.
22. As a quality owner, I want live `client_healthy` to use the same Client Health thresholds as Trial-end evaluation, so that the live line and final qualification do not disagree on the rule set.
23. As a quality owner, I want Trial-end Client Health still written into Trial diagnostics, so that historical Runs remain auditable without the live UI.
24. As a results consumer, I want Result Projection formulas unchanged, so that RSS, CPU, lag, and FD never become throughput or latency metric points.
25. As a results consumer, I want Console/HTML/CSV/XLSX reports to keep reading only versioned Result Projections, so that Online Observation cannot become a second metric authority.
26. As a results consumer, I want `client_healthy` to remain the existing qualification/diagnostic fact rather than a new performance score, so that an unhealthy client explains a Trial without rewriting goodput.
27. As an adaptive-run owner, I want adaptive planning to keep waiting for the canonical Trial Result Projection, so that live RSS or lag cannot steer the next Sweep Point.
28. As a Web or TUI adapter author, I want the live observation envelope to be the same Chassis Online Observation that headless consumes, so that a later Host adapter does not invent a parallel health bus.
29. As a Web or TUI adapter author, I want that envelope to be identity-bearing for run and trial, so that a Host can attach it to the correct Run snapshot.
30. As a protocol owner, I want Target Diagnostics left untouched, so that inference-service Prometheus counters are not mixed into tool self-observation.
31. As a protocol owner, I want Host GPU `nvidia-smi` samples to remain Host Telemetry of the machine running the load generator, so that they are not treated as measured-service DCGM facts.
32. As a diagnostic owner, I want Nsight/NCU profiler windows excluded, so that an explicit profile Trial cannot start from ordinary `run`.
33. As a Plugin author, I want Client Health and Host Telemetry to remain Chassis-injected contracts, so that Benchmark Definition still cannot select a Catalog `telemetry` Plugin.
34. As a Plugin author, I want no new public Plugin Slot for observers or sinks, so that tool self-observation does not become a user-selectable capability.
35. As a configuration author, I want no new required Benchmark Definition Activation, so that existing definitions keep running with observation on by default for measured Trials.
36. As a configuration author, I want existing Client Health thresholds to remain the only knobs for healthy/unhealthy, so that live display does not add a second threshold language.
37. As an operator on a machine without GPU tools, I want Host Telemetry to remain best-effort, so that missing `nvidia-smi` does not fail the Trial.
38. As an operator in a container without cgroup memory limit, I want RSS utilization unavailable rather than fabricated, so that I can still see absolute RSS bytes.
39. As an operator running session workloads, I want in-flight to mean Attempt occupancy, so that I do not confuse it with active Session count.
40. As an operator running open-loop request-rate workloads, I want in-flight versus max-in-flight even when offered rate exceeds admission, so that I can see client occupancy separately from unmet permits.
41. As a log consumer, I want the live observation to be a short stable field set, so that scripts can parse the same names across versions of the progress line.
42. As a code-size owner, I want this work to deepen existing observation adapters and the headless progress snapshot, so that datasets and results packages are not grown for a display concern.
43. As a code-size owner, I want no new orchestration loop, store facade, or workload loop, so that observation remains a subscriber of Chassis samples and Host Events.
44. As a reproducibility owner, I want live observation to stay non-authoritative, so that two replays of the same Persisted Run Facts still produce the same Result Projection even if live samples were dropped.
45. As a sink consumer, I want `render()` after a measured Trial to include the locked numeric names that were sampled, so that exposition and the live line are the same observation family.
46. As a sink consumer, I want a dropped-sample counter in the exposition, so that I can see when the bounded queue lost data.
47. As a Trial auditor, I want final diagnostics to keep peak RSS, CPU utilization, max in-flight, max lag, and Client Health, so that a Run inspected after the process exits still has tool-health evidence.
48. As a Host maintainer, I want collector start/stop to stay per measured Trial, so that warmup-only pressure is not required to publish Host Telemetry series.
49. As a Host maintainer, I want a failure to publish a telemetry sample to increment the collector error count rather than fail the Trial, so that best-effort observation cannot take down Load Execution.
50. As a security owner, I want observation payloads free of prompt text, response bodies, API keys, and credentials, so that a progress line or exposition scrape cannot leak workload content.

## Implementation Decisions

- The feature is Online Observation of the load-generator process during measured Load Execution. Client Health, Host Telemetry, and Runtime in-flight already exist; this spec only attaches and surfaces them.
- Locked live field set: process RSS, process CPU percent, FD utilization, event-loop lag, dispatch lag, current in-flight, frozen max-in-flight, feed starvation, connector utilization, connection-acquisition wait, `client_healthy`, and failing Client Health check names. Missing values are unavailable with reason.
- Headless `run` progress remains the operator surface. Extend the existing progress snapshot that already polls the Result Store for the running Trial; do not start a second watcher, TUI, or SSE client for v1.
- Prefer writing a bounded latest-sample Online Observation envelope onto the running Trial’s existing diagnostics/facts path so the progress poll stays on one store. Do not add a metrics database, a second event bus, or Result Projection metric points.
- Current in-flight is Runtime occupancy from Host Events / engine observation already flowing through Online Observation. Do not ask the Protocol Plugin or Target Diagnostics for queue depth.
- Construct the measured-trial Host Telemetry collector with the existing Prometheus sink. Labels are run identity and trial identity. Queue, downsample, and drop behavior stay as today’s collector contract.
- Do not add a new scrape HTTP server unless an existing Host listener can expose `render()` without a new process or port-management feature. v1 success is: sink is attached, `render()` contains the sampled series, and the operator sees the live line.
- Sampling, sink publish, and progress refresh stay outside `LoadEngine.run_trial`’s command/apply loop. Observation may subscribe to Host Events and read collector latest samples; it must not inject commands.
- Client Health thresholds and Trial-end evaluation remain the Chassis Client Health contract. Live `client_healthy` uses that same rule set on the latest observed values; it does not replace the durable Trial-end record.
- Host GPU samples from the existing system sampler may appear in Host Telemetry exposition as today; they are not part of the required live progress field set and are not Target Diagnostics.
- No Benchmark Definition, Plugin Catalog, or Typed Host Contract additions. No Catalog `telemetry` or `analyzer` Plugin. No Component Host Contract.
- Warmup: do not require Host Telemetry series during warmup. Live progress may show that the running Trial is in warmup and omit measured-only fields rather than invent numbers.
- Cancellation and drain must stop the collector and close sinks in the existing Trial phase cleanup.
- Package budgets: deepen the existing observability adapter and headless progress snapshot. Do not grow the results formula/projection surface. Do not add parallel application orchestration.
- Later Web/TUI Hosts consume this same envelope; they are not implemented here. Generated config forms and a full TUI control plane are a later spec.

## Testing Decisions

A good test asserts operator-visible Online Observation: named values or explicit unavailable reasons, run/trial identity, measured versus warmup, sink attachment, and that Result Projection formulas do not gain tool-resource points. Tests do not assert private task names, sleep intervals, module paths, or SQL layout.

**Primary seam (one):** Online Observation of the benchmark process during measured Load Execution, observed through the two adapters that already exist for progress and Host Telemetry.

1. Headless progress snapshot — extend the existing progress-snapshot tests that seed a running Trial in the Result Store and assert the snapshot. After this work, the snapshot (or the Rich fields derived from it) must expose the locked live field set when a latest-sample envelope is present, and must keep request/session counts. This is the highest operator seam; prefer it over driving `LoadEngine` for display concerns.
2. Host Telemetry collector with Prometheus sink — extend the existing collector/sink tests. Production measured Load Execution must construct the collector with the sink; a focused Load Execution / Trial phase test should observe that after a measured start/stop, `render()` includes run and trial labels and at least the process resource series the system sampler publishes. Do not add a fake Catalog telemetry Plugin.

Do not add a third seam. Do not unit-test Rich markup internals. Do not require E2E against a real inference server for this feature.

Prior art: progress snapshot tests in the console-report suite; collector window/drop/`render()` tests in the telemetry suite; Client Health threshold tests in the health-diagnostics suite (reuse, do not fork a second threshold interpreter); Trial phase execution tests for collector start/stop and diagnostics persistence; projection artifact tests must keep proving `client_healthy` remains a qualification point and that RSS/CPU/lag are absent from formula metric names.

Regression: import-boundary and code-size gates must stay green; observability adapters keep their dedicated budget.

## Out of Scope

- Textual TUI, Web form IDE, and generated forms from Plugin `config_schema`
- Start/stop/edit Definition from a terminal control plane
- Profile Package allowlists, directory-scanned `.py` Plugins, and out-of-repo entry-point provenance
- Nsight/NCU profiler windows and any default profile Trial
- Target Diagnostics / inference-service Prometheus as tool metrics
- Catalog `telemetry` or `analyzer` Plugins
- New Result Projection formulas, schema version bump, or treating SQLite as a metrics database
- Serving a new dedicated metrics HTTP process
- `CANDIDATE_DUE` session arrival, and replacing the live `EventEnvelope` path with `RuntimeCommand`
- Chunk scheduling, Attempt-time wire-body changes, and kitchen-metaphor domain terms

## Further Notes

This spec is the P0 cut from the runtime/plugin/component grill. P1 (out-of-repo Profile Package) was withdrawn: first-party Plugins remain explicit Catalog registration. P2 TUI is a later spec: Textual adapter over existing Run Control, v1 pick-definition/start/stop/observe, forms only from shared `config_schema` compile.

Glossary: Client Health Contract, Host Telemetry Contract, Online Observation, Result Projection, Run Host. Teaching overlay: `.agents/docs/concepts/lifecycle-kitchen-map.md`. Do not put 买菜/炒菜 into code or new ADRs.
