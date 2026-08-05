# Run 与 Trial phase 执行

## run_benchmark 准备顺序

```mermaid
sequenceDiagram
    autonumber
    participant CLI as CLI
    participant APP as run_benchmark
    participant TOKEN as Tokenizer resolver
    participant DATA as Dataset pipeline
    participant PLAN as Trial assembly
    participant MODEL as Model preflight
    participant RESULT as Result database

    CLI->>APP: EffectiveConfig + optional resume_run_id
    APP->>APP: freeze all Plugin registries
    APP->>TOKEN: resolve exact tokenizer or defer auto
    APP->>APP: build preparation ComponentGraph
    APP->>DATA: prepare_dataset in worker thread
    DATA-->>APP: PreparedDataset
    APP->>PLAN: prepare_trial_run in worker thread
    PLAN-->>APP: frozen Selection(s), allocations, cursor
    APP->>MODEL: preflight_model over HTTP
    MODEL-->>APP: authoritative model identity
    APP->>TOKEN: resolve deferred tokenizer if needed
    APP->>APP: rebuild final ComponentGraph
    APP->>APP: probe server diagnostics
    opt remote result sink configured
        APP->>APP: check MySQL connection in worker thread
    end
    APP->>RESULT: _run_prepared_benchmark
    RESULT-->>APP: ApplicationResult
    APP->>DATA: release prepared snapshot in finally
```

固定 workload 的数据基数和 allocation 在模型 preflight 之前完成，因此数据不足不会向目标发送预检以外
的 benchmark 请求。

## Run 初始化与 Trial loop

```mermaid
flowchart TD
    PREP["PreparationSnapshot"] --> RESOLUTIONS["每个初始 Trial<br/>resolve_scheduling_resolution"]
    RESOLUTIONS --> DB["ResultDatabase v5<br/>严格 schema 签名校验"]
    DB --> BEGIN["begin_run<br/>写脱敏 config + manifest + hashes"]
    BEGIN --> RESUME{"resume?"}
    RESUME -->|是| STATUSES["读取已存在 Trial statuses"]
    RESUME -->|否| CLIENT["build_protocol_client"]
    STATUSES --> CLIENT
    CLIENT --> NEXT["trial_run.next_entry"]
    NEXT --> HAS{"有 entry?"}
    HAS -->|否| AGG{"sweep?"}
    HAS -->|是| STATUS{"resume 中已有 status?"}
    STATUS -->|completed| REHYDRATE["从 metric_points 恢复 TrialObservation"]
    STATUS -->|其他已有状态| REFUSE["拒绝覆盖 incomplete Trial"]
    STATUS -->|无| EXECUTE["TrialPhaseExecutor.execute"]
    REHYDRATE --> RECORD["trial_run.record observation"]
    EXECUTE --> RECORD
    RECORD --> NEXT
    AGG -->|是| REPETITIONS["aggregate_repetitions"]
    AGG -->|否| RUN_PROJECT["complete_run_projection"]
    REPETITIONS --> RUN_PROJECT
    RUN_PROJECT --> LOAD["从已持久化 metric_points 加载结果"]
    LOAD --> CLOSE["close ProtocolClient"]
    CLOSE --> POST["reporters -> exporters -> optional sync"]
    REFUSE --> FAIL_RUN["fail_run + close client"]
    EXECUTE -->|异常| FAIL_RUN
```

## TrialPhaseExecutor 生命周期

```mermaid
flowchart TD
    PLAN["ExecutableTrialPlan + SelectionRef"] --> BEGIN_TRIAL["begin_trial<br/>冻结 selection + projection policy"]
    BEGIN_TRIAL --> PUBLISHER["OnlineMetricsReducer + EventPublisher<br/>critical sink = ingestion"]
    PUBLISHER --> INGEST_START["start bounded fact ingestion"]
    INGEST_START --> EVENT["publish TrialStarted"]
    EVENT --> WARMUP{"warmup enabled and count > 0?"}
    WARMUP -->|是| WARMUP_PHASE["_run_phase<br/>isolated workload + policy + feed"]
    WARMUP_PHASE --> WARMUP_OK{"warmup summary failed?"}
    WARMUP_OK -->|是| FAILURE["execution_error"]
    WARMUP_OK -->|否| STEADY_EVENT["change phase to steady"]
    WARMUP -->|否| DIAG_BEFORE["capture server/client diagnostics before"]
    STEADY_EVENT --> DIAG_BEFORE
    DIAG_BEFORE --> RESOURCE["start measured process resource observer"]
    RESOURCE --> MEASURED["_run_phase measured"]
    MEASURED --> BOUNDS["record authoritative measured bounds"]
    BOUNDS --> DIAG_AFTER["capture diagnostics delta"]
    DIAG_AFTER --> CLOSE_INGEST["close ingestion; commit all events"]
    CLOSE_INGEST --> PROJECT["TrialProjection.project single transaction"]
    PROJECT --> SUCCESS["TrialApplicationResult"]
    BEGIN_TRIAL -->|异常| FAILURE
    MEASURED -->|异常| FAILURE
    PROJECT -->|异常| FAILURE
    FAILURE --> CLOSE_INGEST
    CLOSE_INGEST -->|primary error present| FAIL_TRIAL["fail_trial + cleanup diagnostics"]
```

## 单个 phase 的冻结与执行

```mermaid
flowchart TD
    INTENT["PhaseIntent<br/>execution + workload + rank range"] --> RESOLUTION{"measured resolution cached?"}
    RESOLUTION -->|是| APPLY["apply scheduling bindings to graph"]
    RESOLUTION -->|否| BUILD["resolve fresh isolated scheduling policy"]
    BUILD --> APPLY
    APPLY --> FEED["SqliteWorkloadFeed<br/>rank_start/count + count/byte bounds"]
    FEED --> TRIAL_INPUT["resolve_trial_input<br/>policy + duration + drain + byte limits"]
    TRIAL_INPUT --> MANIFEST["record_trial_scheduling<br/>contract + policy hash + bindings"]
    MANIFEST --> ENGINE["new LoadEngine.run_trial"]
    ENGINE --> SUMMARY["TrialSummary + feed diagnostics + bounds"]
    SUMMARY --> WARMUP_CHECK{"warmup and failed > 0?"}
    WARMUP_CHECK -->|是| ERROR["warmup failure aborts measured phase"]
    WARMUP_CHECK -->|否| RETURN["return phase result"]
    ENGINE -. "finally" .-> CLOSE["idempotent feed.close"]
```

warmup 和 measured 每次创建不同 policy 实例、feed 和 `LoadEngine`，避免随机数、Session context 或
connector diagnostics 互相污染。

## Run / Trial 状态

```mermaid
stateDiagram-v2
    [*] --> run_running: begin_run
    run_running --> trial_running: begin_trial
    state trial_running {
        [*] --> warmup
        warmup --> steady: warmup 完成或禁用
        steady --> drain: feed exhausted 或 duration boundary
        drain --> [*]: attempts settled / cleanup
    }
    trial_running --> trial_completed: TrialProjection transaction commits
    trial_running --> trial_failed: execution / persistence / projection failure
    trial_completed --> trial_running: next Trial
    trial_completed --> run_projection: all Trials complete
    trial_failed --> run_failed
    run_projection --> run_completed: RunProjection commits
    run_projection --> run_failed: projection failure
    run_completed --> [*]
    run_failed --> [*]
```

## cleanup 错误优先级

```mermaid
flowchart TD
    EXEC{"execution_error?"}
    EXEC --> CLOSE["attempt ingestion.close"]
    CLOSE --> PERSIST{"ResultPersistenceError?"}
    PERSIST -->|是| PRIMARY_PERSIST["persistence error is primary"]
    PERSIST -->|否| CANCEL{"cleanup cancellation and no earlier error?"}
    CANCEL -->|是| PRIMARY_CANCEL["cancellation is primary"]
    CANCEL -->|否| ORIGINAL["original execution error remains primary"]
    PRIMARY_PERSIST --> FAIL["fail Trial / Run"]
    PRIMARY_CANCEL --> FAIL
    ORIGINAL --> FAIL
    CLOSE -->|secondary cleanup failure| NOTE["redact + diagnostic + exception note"]
```

## 源码锚点

- `perf_benchmark/application/__init__.py`
- `perf_benchmark/application/phase_execution.py`
- `perf_benchmark/application/scheduling.py`
- `perf_benchmark/protocols/discovery.py`
- `perf_benchmark/results/ingestion.py`、`run_projection.py`
