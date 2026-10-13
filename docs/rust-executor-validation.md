# Rust Executor replacement validation

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

> 历史 Worker 实现验证记录。当前实现与验收见 [PyO3 验证](executor-pyo3-validation.md)。

## Scope and measurement boundary

The production execution workers for Chat, Completions, Responses, Embeddings and
Rerank now use Rust. Python still owns request preparation, scheduling, lifecycle,
Metrics and Saver. The SQLite schema and metric definitions are unchanged.

The common worker owns framed IPC, an independent cancellation channel, HTTP,
application-read timestamps, SSE framing and bounded response cleanup. Protocol
crates own response validation, usage and continuation. No Go production worker,
backend selector or compatibility alias remains. The independent benchmark server
keeps its Go implementation and its own clock/module under `benchmarks/`.

The worker uses the OS clock shared by CPython (`CLOCK_UPTIME_RAW` on macOS,
`CLOCK_MONOTONIC` on Linux), with a three-exchange startup check. Timestamping
precedes SSE and JSON parsing. It measures application reads, not NIC/kernel
arrival. Neither protocol parsing nor post-completion HTTP drain moves a frozen
response completion timestamp.

## Correctness and packaging

Validation on macOS arm64, Python 3.12.9, Rust/Cargo 1.87.0:

- `uv lock --check`: passed.
- `uv run pytest -q`: 965 passed, 14 explicitly gated tests skipped. This includes
  partial IPC, stdout backpressure and Cargo compiler-descendant cancellation.
- Rust workspace debug and release tests: 16 passed in each profile.
- Cargo fmt check, Clippy with `-D warnings`, and `git diff --check`: passed.
- Core source accounting: 9,769 physical lines, +163 versus HEAD under the same
  rules; the 8,500 warning and 10,000 hard limits are unchanged. Three additional
  Rust classification checks passed in the 18-test size suite.
- Wheel/sdist built successfully. The installed wheel contains all five protocol
  crates, the shared crate, lockfile and toolchain pin, without Go worker files.
- Installed-wheel tests with `CARGO_NET_OFFLINE=true`: 47 passed across all five
  protocols, including HTTP, certificate rejection, repeated cancellation,
  process death, partial IPC and stdout backpressure.

The full Python run's skips include explicit real-model/dataset, external
observation-stack and performance opt-ins. They are not evidence of successful
real-model or external-stack acceptance.

### Concurrency regression found during validation

A result-completion branch could cancel an in-progress `read_exact` while an IPC
command was only partially received. Re-entering the command reader then lost its
frame boundary. The reader future is now pinned across task reaping. A regression
holds half a command while another request finishes, then checks that the command
and the original result both settle correctly. Failed early measurements remain
in `.scratch/rust-executor-validation/before-ipc-fix/` and are excluded from the
final comparison. Runs overlapping image construction are retained separately in
`overlapped-build/`, also excluded.

## Performance comparison method

Baseline: commit `bb6af53856168a4571cc2936bc8e5efbdf37d083`, exported before replacing
the Go worker to `/tmp/perf-rust-baseline-bb6af538`. Both versions use the same
Python environment and independent Go reference server. The server's clock was
moved out of production code without changing its behavior.

Each case runs five Go/Rust pairs, alternating the within-pair order. Every run
uses one second of warmup and three seconds of measurement, with identical load,
connection policy and response facts. Compilation/handshake precedes the load
clock. Functional checks and container builds finish before measurements; Colima
is returned to its original stopped state. No acceptance threshold is relaxed.

| Case | Harness scenario | Concurrency | Output events/request | Events/s/request | Request payload |
|---|---|---:|---:|---:|---:|
| Short execution | single | 32 | 8 | 100 | 4 KiB |
| Short full pipeline | full | 32 | 8 | 100 | 4 KiB |
| Long streaming execution | single | 256 | 64 | 200 | 4 KiB |
| Large body/full pipeline | full | 16 | 8 | 100 | 1 MiB |
| Live continuation | multi | 32 | 8 | 100 | 4 KiB |

Each run saves its environment, harness/server hashes, correctness counters,
request throughput, TTFT/E2E P99, executor CPU/RSS, host CPU/RSS and server write
statistics. The same output-event-gap diagnostic was added to both harnesses.
This is an event interval, not a claim that arbitrary SSE chunks equal tokens.
The synthetic fixture reports one output token per event; these measurements do
not establish real-model ITL accuracy or server-side prefill/decode performance.

Final comparison progress is in `/tmp/perf-rust-final-compare.log`.
Raw diagnostic measurements are under
`.scratch/rust-executor-validation/`. They are benchmark acceptance evidence,
not an additional Run result store. These short controlled cases do not replace
the existing C1000 performance guardrail.

## Linux/container validation limitation

The production Dockerfile was updated to install Rust, warm all five installed
worker packages and run with offline Cargo and UID 10001. Linux acceptance is
**not complete**. Pulling the official Rust image failed in this environment; a
validation-only image made from the SHA256-verified official Rust 1.87.0 Linux
arm64 archive built successfully, but the production image then timed out after
600 seconds downloading Debian build dependencies. A later validation-only HTTPS
Debian mirror override completed that step, but `uv sync` failed after three
retries fetching `https://pypi.org/simple/setuptools/` (request timeout).
Consequently Linux clock
handshake and non-root offline five-protocol smoke were not executed.

Logs: `/tmp/perf-rust-linux-validate.log` and
`/tmp/perf-rust-linux-smoke.log`; the HTTPS retry is in
`/tmp/perf-rust-linux-https.log`. Colima was stopped again before the native
performance comparison, restoring its initial state. No container acceptance
claim is inferred from the successful macOS installed-wheel tests.

## Upload scheduling correction

The initial five-pair large-body comparison showed a repeatable worker CPU
regression (median 0.55 s versus Go 0.49 s per three-second measurement). Sampling
located cross-thread wakeups between the Tokio I/O driver and the separate
`block_on` thread for body reads. The IPC service now runs as a Tokio task, keeping
reads inside the scheduler without changing worker count, queue bounds or timing.
Five new alternating pairs measured worker CPU 0.42 s versus Go 0.49 s, with
combined host/worker CPU also lower. Initial results are preserved under
`before-scheduler-fix/`; all five cases were rerun for the final comparison.

Build cancellation also terminates the entire Cargo process group, including
compiler descendants. A real subprocess heartbeat test confirms the child stops
and the temporary directory is released.

## Final paired performance results

Medians of five runs per backend; CPU is seconds consumed within each three-second measurement. Each cell is Go → Rust. Combined values include the request host and worker.

| Case | req/s | worker CPU(s) | worker RSS(MiB) | combined CPU(s) | combined RSS(MiB) | TTFT P99(ms) | event gap P99(ms) | server write(us) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| short-single | 373.33 → 384.00 | 0.84 → 0.49 | 20.12 → 11.28 | 1.28 → 0.95 | 124.12 → 115.75 | 11.85 → 11.57 | 10.37 → 10.68 | 14.00 → 14.83 |
| short-full | 388.33 → 388.67 | 0.38 → 0.23 | 19.77 → 11.34 | 1.29 → 1.22 | 209.39 → 202.47 | 10.72 → 10.78 | 10.34 → 10.37 | 6.70 → 7.02 |
| long-single | 829.00 → 828.00 | 2.63 → 1.34 | 39.56 → 23.91 | 3.04 → 1.75 | 153.47 → 137.22 | 5.33 → 5.24 | 5.07 → 5.05 | 3.00 → 2.81 |
| large-full | 187.00 → 187.00 | 0.50 → 0.42 | 51.44 → 17.17 | 1.11 → 1.06 | 238.50 → 203.55 | 16.16 → 15.98 | 11.80 → 11.78 | 8.08 → 8.23 |
| continuation | 384.00 → 383.67 | 0.82 → 0.49 | 20.00 → 11.41 | 1.35 → 1.06 | 124.27 → 116.28 | 10.82 → 10.97 | 10.20 → 10.33 | 13.05 → 13.90 |

All 50 runs had zero failed/cancelled requests, decoder overloads, fatal errors and accuracy errors. Paired loads, request body hashes and server source hashes matched.
The clearest improvement is lower client resource use: worker CPU medians fell
about 16–49% and worker RSS medians about 40–67% in these fixtures. Full-pipeline
throughput is effectively unchanged. Tail latency does not improve uniformly:
short/continuation event-gap medians are slightly higher, with mixed per-pair
changes and occasional host jitter. These samples do not support a blanket
latency or throughput acceleration claim.

## C1000 acceptance is not passed

Two full guardrail invocations retained the original C1000, five-second warmup,
20-second measurement, 64 events at 20 events/s, three repetitions and all
thresholds. Neither invocation passed:

- The first failed the unchanged Python `raw` reference path's loop-lag P99
  limit of 10 ms (10.29 and 10.65 ms). All Rust execution paths completed without
  request/accuracy errors in that invocation.
- The final invocation again exceeded that reference limit (11.38 ms in one
  repetition). Its third `full` repetition also hit `BatchWriterOverloaded` in
  Metrics during warmup. It correctly failed the Run, cancelled outstanding
  requests and retained 767 committed Turns; that run is invalid performance
  evidence, not a successful zero-throughput result.

The other final Rust paths had loop-lag P99 approximately 1.79–3.27 ms and no
request/accuracy errors. Their successful results cannot make the entire
guardrail pass. Logs and all 15 rows from each invocation are retained.

A diagnostic loop preserved C1000, warmup/duration, response cadence and body
size, alternating archived Go and Rust three times. Bounded timing probes around
writer batches and a stack dump on rejection reproduced the same queue overload
in one Go run; all three Rust runs passed. At rejection, the Metrics queue held
8,192 facts while its writer was inside `Timeline.emit` →
`StandardMetricsBackend._distribution_points`. Thus this is also reproducible
with the archived executor and must not be labelled a Rust-specific regression.
The exact cause of the intermittent shared-path saturation remains unproven.

A separate cold Arrow-conversion probe measured 160–204 ms on first conversion
(which imports pandas), versus approximately 0.3 ms afterwards. This is a
hypothesis-generating observation, not proof that Arrow initialization caused
the captured overload: that rejection's stack was in the timeline query. No
Metrics formula, queue capacity, batch size or overload behavior was changed.
Diagnostic hooks live only in a temporary `sitecustomize.py`; they are not part
of production code or the final performance comparison.

The subsequent uninstrumented alternating `full` recheck retained the same
C1000 parameters: Go passed all three runs; Rust passed two and hit Metrics
overload once. Instrumented reproduction in Go therefore does not rule out an
executor-delivery-timing contribution. The saturation remains unresolved; this
replacement must **not** be described as having passed the complete performance
acceptance. No subsequent successful subset erases either failed guardrail.

## Reviewable evidence and remaining gates

[Compressed raw results and source hashes](../benchmarks/reports/rust-executor-bb6af538.json.gz)
include all 50 final paired measurements, both complete guardrails, diagnostic
Go/Rust runs and the uninstrumented C1000 recheck. The archived Go worker's
shared runtime and five protocol packages passed `go test -race`. Final
wheel/sdist artifacts are under `/tmp/perf-rust-dist-final/`; installed-wheel
validation used `/tmp/perf-rust-installed-final/`.

Implementation and macOS functional/package checks are complete. Remaining
acceptance gates are the intermittent C1000 Metrics overload/reference loop lag,
and Linux clock plus non-root offline container smoke after dependency access
is available. Real-model E2E was not enabled because its service/data
prerequisites were not established.
