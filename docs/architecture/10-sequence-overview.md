# 整体时序图

这张图只保留跨层参与者，用来定位一次 benchmark Run 的边界；准备期、运行期和结果期的细节见后续页面。

## 一次 Run 的整体时序

```mermaid
sequenceDiagram
    autonumber
    participant CLI as CLI
    participant APP as Application
    participant DATA as DatasetPipeline
    participant PLAN as TrialAssembly
    participant PREFLIGHT as ModelPreflight
    participant ENGINE as LoadEngine
    participant TARGET as InferenceService
    participant FACTS as ResultFacts
    participant REPORT as Reporter/Exporter

    CLI->>APP: run_benchmark(EffectiveConfig)
    APP->>APP: freeze registries and build preparation graph
    APP->>DATA: prepare_dataset(source, bounds)
    DATA-->>APP: PreparedDataset(snapshot_id)
    APP->>DATA: build Selection and TrialAllocation
    DATA-->>APP: SelectionRef + frozen Trial plans
    APP->>PREFLIGHT: preflight_model(target)
    PREFLIGHT-->>APP: authoritative model identity
    APP->>APP: resolve deferred tokenizer and rebuild final graph
    APP->>FACTS: begin_run(run_id, config + manifest)

    loop each executable Trial
        APP->>FACTS: begin_trial + projection policy
        opt configured warmup
            APP->>ENGINE: run_trial(isolated warmup TrialInput)
            ENGINE->>TARGET: warmup requests
            TARGET-->>ENGINE: responses
            ENGINE-->>FACTS: warmup terminal events
        end
        APP->>ENGINE: run_trial(measured TrialInput)
        loop until feed exhausted or duration boundary
            ENGINE->>TARGET: protocol Attempt
            TARGET-->>ENGINE: stream or JSON response
            ENGINE-->>FACTS: Request / Attempt / Permit / Session events
        end
        ENGINE-->>APP: TrialSummary + diagnostics
        APP->>FACTS: close ingestion and project Trial atomically
        FACTS-->>APP: Trial completed or failure
    end

    APP->>FACTS: aggregate repetitions when configured
    APP->>FACTS: complete Run projection and optional outbox
    FACTS-->>REPORT: persisted facts + metric points
    REPORT-->>CLI: console / HTML / CSV / XLSX
    APP->>DATA: release prepared snapshot in finally
```

## 三个阶段的边界

```mermaid
sequenceDiagram
    participant PREP as Preparation
    participant RUN as Runtime
    participant RESULT as Results
    participant EXT as External services

    PREP->>PREP: config, Plugin graph, tokenizer, dataset, Selection
    PREP->>EXT: model preflight only
    PREP-->>RUN: immutable TrialInput + read-only Feed
    RUN->>EXT: benchmark HTTP Attempts
    RUN-->>RESULT: bounded EventEnvelope queue
    RESULT->>RESULT: facts -> Trial projection -> Run projection
    RESULT-->>EXT: optional remote sync after Run completion
```

## 成功、失败与 resume 的共同骨架

```mermaid
sequenceDiagram
    participant APP as Application
    participant DB as ResultDatabase
    participant TRIAL as TrialExecutor
    participant POST as PostProcess

    APP->>DB: begin_run(manifest)
    alt new Run
        DB-->>APP: status=running
        APP->>TRIAL: execute next Trial
        TRIAL-->>DB: facts + atomic Trial projection
    else explicit resume
        DB-->>APP: validate resume identity
        APP->>DB: read Trial statuses
        alt completed Trial
            DB-->>APP: rehydrate metric_points as observation
        else incomplete Trial
            DB-->>APP: reject overwrite
        end
    end
    alt all Trials complete
        APP->>DB: complete Run + outbox
        APP->>POST: exporters / reporter / sync
    else primary error
        APP->>DB: fail_run(original error)
        APP->>TRIAL: idempotent cleanup
    end
```

源码锚点：`perf_benchmark/application/__init__.py`、`application/phase_execution.py`、
`datasets/pipeline/`、`engine/load_engine.py`、`results/ingestion.py`。
