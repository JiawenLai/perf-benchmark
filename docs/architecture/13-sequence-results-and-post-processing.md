# 结果与后处理时序图

## EventEnvelope 到 Trial projection

```mermaid
sequenceDiagram
    autonumber
    participant ENGINE as LoadEngine
    participant PUB as EventPublisher
    participant QUEUE as BoundedIngestionQueue
    participant WRITER as FactWriter
    participant DB as ResultSQLite
    participant PROJECT as TrialProjection

    ENGINE->>PUB: publish terminal / arrival / Session event
    PUB->>QUEUE: ingest(EventEnvelope)
    QUEUE-->>PUB: await when full
    loop batch_size or flush_interval
        WRITER->>QUEUE: get event batch
        WRITER->>DB: to_thread(_write_batch)
        DB->>DB: arrival facts
        DB->>DB: logical requests + Attempt results
        DB->>DB: Session facts + metric samples
        DB-->>WRITER: commit batch transaction
    end
    ENGINE-->>PUB: phase complete
    PUB->>QUEUE: close sentinel
    WRITER->>DB: flush final batch
    WRITER-->>PROJECT: all facts committed
    PROJECT->>DB: read frozen policy + measured bounds
    PROJECT->>DB: recompute summaries/windows/quality
    PROJECT->>DB: write metric_points + diagnostics
    PROJECT->>DB: delete temporary metric_samples
    PROJECT->>DB: set Trial completed in same transaction
```

## 多 Trial Run projection

```mermaid
sequenceDiagram
    participant APP as Application
    participant DB as ResultSQLite
    participant AGG as RepetitionAggregator
    participant RUN as RunProjection
    participant OUTBOX as ResultOutbox

    loop each planned Trial
        APP->>DB: execute Trial and project facts
        DB-->>APP: completed Trial summary
    end
    opt sweep repetitions
        APP->>AGG: aggregate_repetitions(run_id)
        AGG->>DB: read repetition metric_points
        AGG->>DB: write sweep-point availability/statistics
    end
    APP->>RUN: complete_run_projection(run_id, sink kinds)
    RUN->>DB: verify every Trial completed + metric_points exist
    alt incomplete
        DB-->>RUN: rollback and reject Run projection
    else complete
        RUN->>DB: read manifest, configs, summaries, sweep points
        RUN->>OUTBOX: INSERT canonical payload ON CONFLICT DO NOTHING
        RUN->>DB: set Run completed
    end
```

## Export 执行

```mermaid
sequenceDiagram
    participant CLI as export command
    participant SERVICE as ReportService
    participant DB as ResultSQLite
    participant EXEC as PostProcessExecutions
    participant PLUGIN as Exporter
    participant FILE as Artifact file

    CLI->>SERVICE: resolve trial or run comparison scope
    CLI->>EXEC: start execution_id per affected Run
    SERVICE->>DB: fetch facts/metric points in bounded batches
    SERVICE->>PLUGIN: render HTML / CSV / XLSX
    PLUGIN->>FILE: write requested artifact
    FILE-->>SERVICE: output path
    SERVICE->>FILE: stream SHA-256
    alt success
        SERVICE->>EXEC: complete(path, hash)
    else renderer or filesystem error
        SERVICE->>EXEC: fail(redacted error)
    end
    EXEC-->>CLI: artifact or propagated error
```

## Outbox remote sync

```mermaid
sequenceDiagram
    participant COMMAND as run or sync-remote
    participant PROJECT as RunProjection
    participant OUTBOX as ResultOutbox
    participant EXEC as PostProcessExecutions
    participant SINK as ResultSink
    participant MYSQL as RemoteStore

    COMMAND->>PROJECT: ensure completed Run payload exists
    PROJECT->>OUTBOX: create pending row for sink kind
    COMMAND->>OUTBOX: claim pending rows(limit)
    OUTBOX-->>COMMAND: payload + run_id
    COMMAND->>EXEC: start new execution_id
    COMMAND->>SINK: deliver(payload)
    SINK->>MYSQL: transactional upsert
    alt delivered
        MYSQL-->>SINK: success
        SINK-->>COMMAND: delivered
        COMMAND->>OUTBOX: mark delivered_at
        COMMAND->>EXEC: complete execution
    else failed
        MYSQL-->>SINK: error
        SINK-->>COMMAND: failure
        COMMAND->>OUTBOX: increment attempts + last_error
        COMMAND->>EXEC: fail execution
    end
```

## Reproject

```mermaid
sequenceDiagram
    participant CLI as reproject command
    participant DB as ResultSQLite
    participant PROJECT as TrialProjection

    CLI->>DB: validate Run and load Trial rows
    DB-->>CLI: completed Trials + measured bounds + old formula
    CLI->>CLI: build typed TrialProjectionRequest list
    alt dry-run
        CLI-->>CLI: print from/to formula versions only
    else write mode
        loop each Trial
            CLI->>PROJECT: project(request)
            PROJECT->>DB: recompute from persisted facts
            PROJECT->>DB: preserve old formula points and write new version
        end
        PROJECT-->>CLI: current projections committed
    end
```

源码锚点：`results/ingestion.py`、`projection.py`、`repetitions.py`、`run_projection.py`、
`post_process.py`、`export_execution.py`、`reports.py`、`cli/commands/export.py`、`sync.py`、`reproject.py`。
