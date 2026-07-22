# Functional Coverage Matrix

This matrix is the migration ledger between the original `benchmark/` package
and the blueprint-driven rewrite. A row is `complete` only when the new path
has contract tests and application-level evidence. File presence or a similar
class name is not sufficient.

> Important: the old/new audit also covers legacy CLI, static sweep, metadata,
> dataset aliases, release assets and offline tools. See
> [`coverage_audit.md`](coverage_audit.md). Explicit retirements and real-service
> environment acceptance mean this matrix is not a byte-for-byte compatibility
> claim.

Status meanings:

- `complete`: required behavior is implemented and covered by new tests.
- `partial`: the main path exists, but named legacy behavior or a blueprint
  gate is still missing.
- `missing`: no replacement has been implemented.
- `retired`: behavior is intentionally removed with a documented replacement.

## Data Plane

| Original capability | New owner | Status | Evidence / remaining work |
|---|---|---:|---|
| JSONL, JSON array/object, CSV, XLSX, Parquet input | `datasets.readers` | complete | Streaming reader and eager-read tests |
| OpenAI request/response log normalization | `OpenAIMessagesNormalizer` | complete | Pipeline and conversation tests |
| Group by conversation/user, stable time sort, idle-gap sessions | `ConversationTraceBuilder` | complete | Disk-backed builder tests |
| Bounded staging/prepared/selection lifecycle | `DatasetPipeline`, SQLite stores | complete | Memory, cache and cursor tests; typed budget includes ingest, prefetch and both simultaneously live build SQLite caches |
| All/first/random-without-replacement/per-group sampling | `SamplingService` | complete | Sampling and rank-window tests |
| Preserve/historical/random ordering | `SamplingService` | complete | Deterministic selection tests |
| Trial reuse/disjoint sweep data | `SweepPlanner` | complete | Sweep planner tests |
| Cache TTL/LRU, run-scoped cleanup and `max_work_db_bytes` | dataset runtime | complete | Cache lifecycle and partial-build cleanup contracts |
| Sequential mixed-file directory reader | `DirectoryReader` | complete | Stable ordering and lazy cross-file failure contracts |
| Local HuggingFace/Arrow IPC shard scanner | `ArrowReader` | complete | File/stream IPC and bounded shard batch contracts |
| Remote HuggingFace dataset resolution/download | `HuggingFaceReader` | complete | Pinned-revision streaming source manifest contracts |
| Alpaca, GSM8K, HumanEval, MBPP, Math500, OpenQA mappings | mapped recipe normalizer | complete | Shared recipe contracts, optional tokenizer adapter and application tests |
| ShareGPT single-turn and multi-turn | dataset recipes | complete | Recorded snapshots, append-actual turns and trace builder contracts |
| Loogle, MT-Bench multi-turn | conversation recipes | complete | Context-mode, shared-prefix and safe QA parsing contracts |
| CodeReview, LongBench, Mediway, SaleAgent, Sznsh | mapped recipe normalizer | complete | Shared mapping and configuration contracts |
| Costrict structured request/SSE records | `CostrictNormalizer` | complete | Chat/completion, compressed prompt and usage contracts |
| JSONKV and Filtered length-bucket objects | object readers and mapped recipes | complete | Incremental key/value and bucket-item expansion contracts |
| Synthetic text/token workloads | `SyntheticTokenReader` | complete | Incremental exact token generation plus bounded corpus windows, weighted custom lengths and dependency-aware cache keys |
| Synthetic multi-turn workloads | `SyntheticTokenReader`/conversation builder | complete | Incremental per-turn generation, weighted turn/input/output lengths, recorded/incremental context and deterministic pacing |
| Synthetic rerank, image and audio | synthetic source/file references | complete | Bounded rerank rows, PNG/WAV assets, cache-hit restoration, prepared file references and send-time image materialization |

## Protocol Plane

| Original capability | New owner | Status | Evidence / remaining work |
|---|---|---:|---|
| OpenAI chat stream/non-stream/tools/reasoning/usage | `openai_chat` | complete | Saved desensitized SSE/JSON fixtures, offline decoder tests and fake-server stream/non-stream/4xx/5xx/timeout/cancel contracts |
| MindIE request ID and embedded errors | chat target variant | complete | Declarative variant tests |
| KTS `event: done` and empty content chunks | chat decoder variant | complete | Variant tests |
| Mistral chat | chat target variant | complete | Application routing tests |
| OpenAI completions | `openai_completions` | complete | Encoder/decoder/application tests |
| Embeddings and rerank | `openai_vectors` | complete | Large-vector bounded decoder tests |
| OpenAI multimodal chat | chat structured content | complete | End-to-end content preservation test |
| OpenAI audio file upload | `openai_audio` | complete | File-reference multipart test |
| Shared connection pool, timeout and error mapping | protocol client/transport | complete | Frozen header/timeout middleware, per-request timeout enforcement and client tests; protocol layer is 645 AST-normalized logical lines |

## Workload And Session Plane

| Original capability | New owner | Status | Evidence / remaining work |
|---|---|---:|---|
| Closed-loop fixed concurrency | `FixedConcurrencyController` | complete | Fake-clock and in-flight tests |
| Open-loop deterministic/Poisson/Gamma RPS | `RequestRateController` | complete | Absolute due-time and seed tests; typed permit and dispatch-lag facts reject post-duration phantom permits |
| Historical request replay | `HistoricalReplayController` | complete | Time-scale and typed dispatch-lag fact tests |
| Fixed active sessions | session engine | complete | Replacement, serial-turn, bounded queue-snapshot and failure tests |
| Session-aware fixed RPS | session-rate engine | complete | Global permit and typed queue/dispatch-lag/unmet-permit tests; report persists target active sessions and lifecycle-integrated time-weighted actual active sessions; no permit fact is emitted after workload completion |
| zero/fixed/recorded/arrival-gap/distribution think time | think-time policies | complete | Policy and session engine tests |
| Recorded and append-actual-output context | context policies | complete | Session context tests; append-actual uses a typed frozen per-session byte bound and rejects growth atomically |
| End-session/retry/skip/abort error handling | shared session transition and typed error policy | complete | Stable public enum actions are frozen in workload config and reports; JSON values remain compatible, bounded retry reuses identical input, skip advances, and abort publishes session failure before failing the trial |
| Weighted/fixed-rate/historical session admission | admission policies | complete | Policy, config and engine tests; internal READY/NEW actions are typed and a session ID equal to `new` has a collision regression test |
| `ready_dispatch`: FIFO/round-robin/random | ready queue policy | complete | Seeded bounded queue policy tests |
| Fixed-concurrency duration/stress mode | controller stop policy | complete | Deadline stops admission and drains in-flight requests; every workload freezes a bounded drain timeout, emits `TrialDrainTimedOut`, cancels remaining tasks and persists the Trial as `drain_timeout` |
| Cycle/with-replacement workload | selection/cursor | complete | Finite-only cycle re-executes the rank query |
| Legacy per-client multi-turn pacing | `LegacyClientLanesController` | complete | Bounded serial client lanes, round-robin/random conversation choice, response-completion-based exponential pacing and append-actual context contracts |
| Multi-turn skip-first/request-turn cap | session runtime window | complete | Shared bounded runtime window; fixed-session and session-RPS tests |
| Per-conversation warmup-step | session phase planning/state store | complete | Two-phase run; actual output is disk-backed and seeds measured append-actual context |

## Results And Operations

| Original capability | New owner | Status | Evidence / remaining work |
|---|---|---:|---|
| SQLite run/trial/request/session facts | `SqliteResultStore` | complete | Schema version 8 uses JSON columns for redacted config/manifest, workload/summary/diagnostics and selection; request ITL is one JSON list per request and raw token offsets are cleared as process data, while legacy v7 ITL rows are migrated. Derived `metric_samples` are bounded trial-time cache rows deleted after finalization; reports recompute from facts. Facts cover runs, trials, requests, metrics and sessions, plus outbox/post-process tables. Migration and persistence tests preserve attempt, phase and distinct scheduled/started offsets; session projection persists retry-deduplicated `turns_started`; bounded writer failure records `incomplete_persistence`; Run manifest embeds redacted config/hash, target model and frozen components, while each Trial records selection ID/hash/rank range |
| Core latency/token/throughput metrics | result formulas/reducer/store | complete | Synchronous bounded online reducer and SQLite offline summary consume the same versioned formula iterator and public `MetricName`; golden event tests compare counts, means, session arrival/success rates and session durations |
| CSV, bounded HTML and split XLSX export | `ReportQueryService` and renderers | complete | Public Trial/phase request query and CSV/XLSX schema preserve `attempt_id` and `phase`; HTML restores the legacy blue header, environment/metadata cards, KPI overview and expandable details while using bounded SQL histograms; layout implementations remain outside the query class; atomic export failure records a `report` post-process failure without invalidating the completed Run |
| Warmup excluded from steady metrics | typed Trial/Phase events, reducer/store | complete | One frozen publisher spans WARMUP/STEADY/DRAIN; warmup terminal events are excluded while drain terminal events remain measured |
| Distribution plots/report | bounded SQL histogram model/HTML renderer | complete | Fixed-bin token/session/latency distributions; no sample lists |
| Multi-run comparison report | aligned comparison query model | complete | Canonical workload scenarios shared by bounded CSV/XLSX/HTML renderers; legacy case/focus and metric-stat selectors map to the same model |
| SLA/goodput criteria and auto tuner | typed quality results/adaptive sweep planner | complete | SQL request intersection, persisted trial SLA, deterministic boundary bisection |
| MySQL outbox and post-run sync | result outbox/post-run service | complete | Transactional projection into the fixed legacy `meta_data`/`metrics_data` tables, old duplicate key semantics, retryable failure record; no DDL or remote I/O in HTTP event handling |
| Process/client health diagnostics | dataset/run manifests and trial diagnostics | complete | Counts, target/actual request rate, target/time-weighted actual active sessions, unmet permits, dispatch lag, cache/DB/RSS, dual prefetch bounds, feeder/scheduler waits, persistence queue high-water, event-loop lag and actual WARMUP/STEADY/DRAIN monotonic windows are persisted and reported; SQLite fetch uses a serial worker |
| Client hot-path overhead | legacy fixture and `LoadEngine` characterization gate | complete | 10/100 immediate requests at concurrency 16; separate multi-run median budgets for p95 dispatch and process CPU/request exercise default UUID and typed event delivery |

## CLI And Compatibility

| Original capability | New owner | Status | Evidence / remaining work |
|---|---|---:|---|
| `run`, `validate`, `export` CLI | `cli.py` | complete | CLI/config application tests cover stable 0/2/3/4/130 run exit codes and preserve export I/O failures |
| Typed effective config and secret redaction | `config` | complete | Config tests prove API key, MySQL password and custom header values do not enter SQLite, HTML or logs |
| Legacy flat CLI/TOML translation | `LegacyConfigTranslator` | complete | All 95 old long flags have a tested decision in `legacy_cli_matrix.md`; typed mappings preserve supported runtime semantics, while unsafe or non-lossless cases fail with migration errors |
| Legacy schema export | `config.schema_export` | complete | Schema v2 is generated from current typed models; legacy field helpers and atomic CLI artifact export are covered |
| Old/new fixture comparison | `verify_legacy_fixture` | complete | Bounded stable-field comparison covers fixed, RPS, historical replay, per-user replay and multi-turn terminal/token/summary fixtures |

Legacy compatibility intentionally does not recreate one old configuration semantic:

- `dynamic_max_concurrency = inf` is retired because it permits in-flight state to
  grow with dataset size. Set a finite bound; finite closed-loop, RPS and replay
  modes retain their original pacing policy.

## Completion Gates

The core rewrite, deployment and target inference-service gates below are
satisfied. Explicitly retired semantics remain separately recorded in
`docs/coverage_audit.md`.

1. Every row currently represented in this matrix has a contract test. This
   does not cover the additional old-version entries listed in the audit.
2. Bounded old/new fixture comparison covers fixed concurrency, request RPS,
   historical replay, per-user replay and multi-turn client lanes.
3. The 100k/1m/2m preparation staircase reports 45.14/45.25/45.42 MiB RSS;
   the same nightly run also prepares one 2-million-row user group below the
   120 MiB bound. `test_disk_full_during_ingest_cleans_every_partial_database`
   verifies that injected disk-full failures leave no staging or prepared fragments.
4. The full suite passes with 449 tests; the separately enabled large-data
   gate passes in addition. Import-boundary and bytecode compilation checks
   pass.
5. Production Python is 8,182 AST-normalized logical lines, with no file above
   450. The bounded core surface (`core + engine + application/`) is 2,102.
   Package budgets are datasets 2,150, protocols 645 and results 1,199.
6. The new config path plus new CLI is 515 logical lines. Legacy
   CLI/TOML translator and compatibility schema are isolated and counted in
   total production LOC, but excluded from the new-path budget as required by
   the blueprint's compatibility-period rule.
