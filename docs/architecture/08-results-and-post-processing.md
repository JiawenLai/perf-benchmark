# 结果、报告与后处理流程

## 事实摄取

```mermaid
flowchart TD
    EVENTS["EventPublisher EventEnvelope"] --> FILTER{"持久化事实类型?"}
    FILTER -->|否| REDUCER["online reducer only"]
    FILTER -->|是| QUEUE["bounded asyncio.Queue"]
    QUEUE --> HIGH["record queue high-water"]
    HIGH --> WORKER["single ingestion worker"]
    WORKER --> TRIGGER{"batch_size / flush_interval / close sentinel"}
    TRIGGER --> BATCH["event batch"]
    BATCH --> THREAD["asyncio.to_thread"]
    THREAD --> TX["one SQLite transaction"]
    TX --> ARRIVAL["arrival_facts"]
    TX --> REQUEST["logical_requests + request_results"]
    TX --> SESSION["session_results"]
    TX --> SAMPLES["measured metric_samples"]
    TX -->|任一 writer 失败| ROLLBACK["rollback whole batch<br/>ResultPersistenceError"]
```

## canonical result facts

```mermaid
flowchart TB
    RUNS[("runs")] --> TRIALS[("trials")]
    TRIALS --> LOGICAL[("logical_requests<br/>one demand / one terminal")]
    LOGICAL --> ATTEMPTS[("request_results<br/>one row per Attempt")]
    TRIALS --> SESSIONS[("session_results")]
    TRIALS --> ARRIVALS[("arrival_facts<br/>unmet Permit")]
    TRIALS --> SAMPLES[("metric_samples<br/>temporary projection input")]
    TRIALS --> POINTS[("metric_points<br/>versioned derived facts")]
    RUNS --> OUTBOX[("result_outbox")]
    RUNS --> POST[("post_process_executions")]
```

Rejected、Expired 和 Unmet Permit 不会伪装成 HTTP failure；retry 会增加同一 `request_id` 的 Attempt
行并保留独立 `attempt_id`。

## Trial projection 原子事务

```mermaid
flowchart TD
    REQUEST["TrialProjectionRequest<br/>trial_id + duration + diagnostics"] --> LOAD["读取冻结 projection policy"]
    LOAD --> FACTS["流式/聚合读取 persisted facts"]
    FACTS --> WINDOWS["overall + measured/steady windows"]
    WINDOWS --> SUMMARY["throughput / latency / token / Session summaries"]
    SUMMARY --> HEALTH["client health + server/feed/runtime diagnostics"]
    HEALTH --> QUALITY["goodput / sweep guard / capacity criteria"]
    QUALITY --> POINTS["write versioned metric_points"]
    POINTS --> DIAG["write diagnostics + steady_duration_ns"]
    DIAG --> DELETE["delete temporary metric_samples"]
    DELETE --> COMPLETE["最后 set Trial status=completed"]
    LOAD -->|contract/formula/policy invalid| ROLLBACK["rollback transaction"]
    FACTS -->|invariant failure| ROLLBACK
    POINTS -->|write failure| ROLLBACK
```

Trial 不能在指标、diagnostics 和稳定窗口之前标记完成。

## repetition 与 sweep point 聚合

```mermaid
flowchart TD
    TRIAL_POINTS["completed repetition metric_points"] --> GROUP["group by sweep point_id"]
    GROUP --> QUALIFY["count valid / expected / missing repetitions"]
    QUALIFY --> MIN{"valid >= min_valid_repetitions?"}
    MIN -->|否| UNAVAILABLE["point metric availability=unavailable"]
    MIN -->|是| BOOTSTRAP["seeded aggregate statistics / confidence facts"]
    BOOTSTRAP --> POINT["scope=sweep-point metric_points"]
    POINT --> CAPACITY["repetition_qualified + capacity evidence"]
    UNAVAILABLE --> CAPACITY
```

## Run projection 与 outbox

```mermaid
flowchart TD
    RUN_ID["run_id"] --> COMPLETE_RUN["set Run completed idempotently"]
    COMPLETE_RUN --> OUTBOX_CONFIG{"remote sink kinds configured?"}
    OUTBOX_CONFIG -->|否| DONE["commit Run status"]
    OUTBOX_CONFIG -->|是| VERIFY{"all Trials completed and have metric_points?"}
    VERIFY -->|否| ERROR["rollback: cannot project incomplete Run"]
    VERIFY -->|是| READ["read config + manifest + Trial summaries + sweep points"]
    READ --> PAYLOAD["canonical remote payload schema v5"]
    PAYLOAD --> INSERT["INSERT result_outbox<br/>ON CONFLICT DO NOTHING"]
    INSERT --> PENDING[("pending outbox")]
```

## report 与 export

```mermaid
flowchart TD
    SCOPE{"export scope"}
    SCOPE -->|trial_id| TRIAL["ReportService.load_trial"]
    SCOPE -->|run_id(s)| COMPARISON["build aligned comparison rows"]
    TRIAL --> QUERY["bounded SQLite query / fetchmany"]
    COMPARISON --> QUERY
    QUERY --> RENDERER{"exporter binding"}
    RENDERER -->|html| HTML["HTML report"]
    RENDERER -->|csv| CSV["CSV artifact(s)"]
    RENDERER -->|xlsx| XLSX["XLSX workbook"]
    SCOPE --> START["PostProcessExecutions.start per affected Run"]
    START --> RENDERER
    HTML --> HASH["stream file SHA-256"]
    CSV --> HASH
    XLSX --> HASH
    HASH --> COMPLETE["execution completed<br/>artifact_path + artifact_hash"]
    RENDERER -->|exception| FAILED["execution failed<br/>original error"]
```

## remote sync

```mermaid
flowchart TD
    COMMAND["run completion or sync-remote"] --> PROJECT["complete_run_projection idempotently"]
    PROJECT --> CLAIM["sync_pending selects pending outbox by limit"]
    CLAIM --> EXEC["start Post-process Execution"]
    EXEC --> DELIVER["ResolvedResultSink.deliver payload"]
    DELIVER --> RESULT{"remote transaction result"}
    RESULT -->|success| OUTBOX_DONE["outbox delivered_at + execution completed"]
    RESULT -->|failure| OUTBOX_FAILED["outbox attempts + last_error<br/>execution failed"]
    OUTBOX_FAILED --> RETRY["later explicit sync creates another execution"]
    RETRY --> CLAIM
    OUTBOX_DONE --> LOCAL["canonical local facts retained"]
```

## reproject

```mermaid
flowchart TD
    CLI["reproject --db --run-id"] --> EXISTS{"Run exists?"}
    EXISTS -->|否| FAIL["ValueError"]
    EXISTS -->|是| TRIALS["load Run Trials in DB order"]
    TRIALS --> ELIGIBLE{"completed + valid measured bounds<br/>+ supported projection contract?"}
    ELIGIBLE -->|否| FAIL
    ELIGIBLE -->|是| REQUESTS["build typed TrialProjectionRequest*"]
    REQUESTS --> DRY{"--dry-run?"}
    DRY -->|是| PLAN["print from/to formula versions"]
    DRY -->|否| PROJECT2["project each Trial from persisted facts"]
    PROJECT2 --> PRESERVE["旧 formula metric_points 保留<br/>写入当前 formula version"]
    PRESERVE --> PLAN
```

## Run / Trial 状态

```mermaid
stateDiagram-v2
    [*] --> run_running: begin_run
    run_running --> trial_running: begin_trial
    trial_running --> trial_completed: projection commits
    trial_running --> trial_failed: execution or persistence failure
    trial_completed --> trial_running: next Trial
    trial_completed --> run_completed: all Trials projected
    trial_failed --> run_failed
    run_running --> run_failed: Run-level failure
    run_completed --> run_running: explicit valid resume
    run_running --> run_completed: rehydrate completed Trials and finish
    run_completed --> [*]
    run_failed --> [*]
```

## Post-process Execution 状态

```mermaid
stateDiagram-v2
    [*] --> pending: outbox created
    [*] --> running: export starts
    pending --> running: sync claims outbox
    running --> completed: artifact committed or delivery succeeds
    running --> failed: renderer / filesystem / remote error
    failed --> retry_pending: facts retained
    retry_pending --> running_new: new execution_id
    running_new --> completed: retry succeeds
    running_new --> failed: retry fails
    completed --> [*]
```

## 源码锚点

- `perf_benchmark/results/schema.py`、`models.py`
- `perf_benchmark/results/ingestion.py`
- `perf_benchmark/results/projection.py`、`reducer.py`、`quality.py`、`occupancy.py`
- `perf_benchmark/results/repetitions.py`、`run_projection.py`
- `perf_benchmark/results/reports.py`、`export_execution.py`
- `perf_benchmark/results/post_process.py`、`mysql.py`
- `perf_benchmark/cli/commands/export.py`、`sync.py`、`reproject.py`
