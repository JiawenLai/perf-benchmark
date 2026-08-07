# 系统总览

## 端到端主流程

```mermaid
flowchart TD
    CLI["CLI<br/>console_main -> cli.runtime.main"] --> CONFIG["EffectiveConfig<br/>TOML + --set + direct CLI"]
    CONFIG --> PRE_EXEC["PreparationExecutionStore.begin<br/>payload 处理前持久化 running identity"]
    PRE_EXEC --> PRE_GRAPH["WorkloadPreparer<br/>解析 typed Preparation Intent"]
    PRE_GRAPH --> DATASET["DatasetPreparer<br/>流式规范化与 Candidate 索引"]
    DATASET --> PREPARED[("Prepared Dataset<br/>Canonical Records + Candidates")]
    PREPARED --> SELECT["Selection<br/>Policy + derived Demand"]
    SELECT --> SELECTION[("Frozen Selection SQLite<br/>rank + identity + manifest")]
    SELECTION --> PLAN["Workload Construction<br/>selected-only Prepared Workload"]
    PLAN --> PREFLIGHT["Model preflight<br/>确认服务模型 identity"]
    PREFLIGHT --> FINAL_GRAPH["Final ComponentGraph<br/>协议与 tokenizer identity 冻结"]
    FINAL_GRAPH --> PRE_SUCCESS["PreparationExecutionStore.succeed<br/>原子冻结 Prepared Dataset + Selection identities"]
    PRE_SUCCESS --> PRE_REF["immutable PreparationSuccessRef"]
    PRE_REF --> RUN["LoadExecutor<br/>Run manifest + Trial loop"]
    RUN --> PHASE["TrialPhaseExecutor.execute<br/>warmup -> steady -> drain"]
    PHASE --> FEED["SqliteWorkloadFeed<br/>只读、有界 rank window"]
    FEED --> ENGINE["LoadEngine.run_trial<br/>唯一确定性 async loop"]
    ENGINE --> CLIENT["ProtocolClient.execute<br/>encode -> HTTP -> decode"]
    CLIENT --> TARGET["LLM inference service"]
    TARGET --> CLIENT
    ENGINE -. "EventEnvelope" .-> INGEST["PersistedFactIngestion<br/>有界队列与批量事务"]
    INGEST --> FACTS[("Result SQLite v5<br/>原始运行事实")]
    FACTS --> TRIAL_PROJECT["ResultProcessor<br/>immutable Trial Result Projection"]
    TRIAL_PROJECT --> RUN_PROJECT["immutable Run Result Projection"]
    RUN_PROJECT --> REPORT["projection-specific Reporter / Exporter"]
    RUN_PROJECT --> SYNC["projection-specific remote sync"]
    DATASET -. "finally release" .-> RELEASE["run-scoped snapshot cleanup"]
    PRE_GRAPH -. "failure / cancellation" .-> PRE_TERMINAL["PreparationExecutionStore.fail<br/>sanitized failed / cancelled"]
    DATASET -. "failure / cancellation" .-> PRE_TERMINAL
    PLAN -. "failure / cancellation" .-> PRE_TERMINAL
    PREFLIGHT -. "failure / cancellation" .-> PRE_TERMINAL
    RELEASE -. "secondary cleanup fact" .-> PRE_JOURNAL[("Preparation Execution journal")]
    PRE_EXEC -. "running" .-> PRE_JOURNAL
    PRE_SUCCESS -. "succeeded" .-> PRE_JOURNAL
    PRE_TERMINAL -. "failed / cancelled" .-> PRE_JOURNAL
```

关键顺序是：数据与选择先冻结，网络预检随后发生；运行期只读 Prepared Workload，事件先持久化为事实，
展示和远端同步最后发生。

## 分层与依赖方向

```mermaid
flowchart TB
    subgraph ENTRY["入口"]
        CLI2["cli"]
        CONFIG2["config"]
    end
    subgraph COMPOSE["组合与领域"]
        APP["application<br/>唯一 composition root"]
        CORE["core<br/>领域 DTO / event / lifecycle"]
    end
    subgraph CAP["能力模块"]
        DATA["datasets<br/>read / adapt / build / select / feed"]
        ENGINE2["engine<br/>schedule / session / retry / drain"]
        PROTOCOL["protocols<br/>HTTP encode / transport / decode"]
        RESULTS["results<br/>facts / projection / report / sync"]
        GENERATION["generation<br/>profile / distributions"]
    end
    subgraph EXTERNAL["外部边界"]
        SOURCE["Dataset / tokenizer sources"]
        SERVICE["Inference service"]
        SQLITE[("Prepared / Selection / Result SQLite")]
        REMOTE[("Optional MySQL")]
    end

    CLI2 --> CONFIG2
    CLI2 --> APP
    APP --> CORE
    APP --> DATA
    APP --> ENGINE2
    APP --> PROTOCOL
    APP --> RESULTS
    DATA --> CORE
    ENGINE2 --> CORE
    PROTOCOL --> CORE
    RESULTS --> CORE
    GENERATION --> CORE
    SOURCE --> DATA
    SOURCE --> APP
    DATA --> SQLITE
    ENGINE2 --> PROTOCOL
    PROTOCOL --> SERVICE
    RESULTS --> SQLITE
    RESULTS -. "outbox delivery" .-> REMOTE
```

`core` 不依赖 CLI、HTTP 或 SQLite；`engine` 不解释 payload；`protocols` 不控制调度；`results` 不反向
驱动当前 Trial。

## 可追溯制品谱系

```mermaid
flowchart LR
    RAW["Raw source + declared revision"] --> SOURCE_HASH["source_hash"]
    TOKENIZER["Tokenizer files + verified fingerprint"] --> PIPELINE_HASH["pipeline_hash"]
    BINDINGS["Loader / Normalizer / Builder bindings"] --> PIPELINE_HASH
    SOURCE_HASH --> SNAPSHOT_ID["snapshot_id"]
    PIPELINE_HASH --> SNAPSHOT_ID
    SNAPSHOT_ID --> PREP[("Prepared snapshot")]
    PREP --> SELECTOR["Selection Policy + Demand + algorithm"]
    SELECTOR --> SEL_ID["selection_id + ranked Candidate hash"]
    SEL_ID --> SEL[("Selection artifact")]
    SEL --> ALLOC["warmup/measured rank ranges"]
    ALLOC --> ALLOC_HASH["allocation_hash + rank ID hashes"]
    ALLOC_HASH --> TRIAL["Trial manifest"]
    GRAPH["component_graph_hash"] --> RUN_MANIFEST["Run manifest"]
    TRIAL --> RUN_MANIFEST
    PREP --> RUN_MANIFEST
    FORMULA["projection contract + formula version"] --> RUN_MANIFEST
    RUN_MANIFEST --> FACT_DB[("Result facts")]
    FACT_DB --> METRICS["versioned metric_points"]
    FACT_DB --> POST["append-only Post-process Execution"]
```

## 阻塞工作与 async 热路径

```mermaid
flowchart LR
    subgraph EVENT_LOOP["Event loop"]
        ORCHESTRATE["run_benchmark / phase executor"]
        ENGINE3["LoadEngine async loop"]
        HTTP["aiohttp transport"]
        QUEUE["bounded event queue"]
        ORCHESTRATE --> ENGINE3 --> HTTP
        ENGINE3 --> QUEUE
    end
    subgraph THREADS["显式线程边界"]
        PREPARE["dataset prepare / tokenizer load"]
        FEED_IO["single-worker SQLite feed"]
        FACT_WRITE["SQLite batch commit"]
        PROJECT["projection / report / export"]
        REMOTE2["MySQL preflight / delivery"]
    end
    ORCHESTRATE -->|run_blocking / to_thread| PREPARE
    ENGINE3 -->|run_in_executor| FEED_IO
    QUEUE -->|to_thread| FACT_WRITE
    ORCHESTRATE -->|run_blocking| PROJECT
    ORCHESTRATE -->|to_thread| REMOTE2
```

## 跨层失败传播

```mermaid
flowchart TD
    FAILURE{"失败发生在哪一层?"}
    FAILURE -->|配置 / graph / preparation| PRE_RUN["Run 前显式失败<br/>不发目标请求"]
    FAILURE -->|协议请求| RESULT["统一 RequestResult failure"]
    RESULT --> POLICY{"retry / Session error policy"}
    POLICY -->|retry| ATTEMPT["同一 Logical Request<br/>新 attempt_id"]
    POLICY -->|terminal| EVENT["发布唯一终态事件"]
    FAILURE -->|事实写入| PERSIST["ResultPersistenceError"]
    PERSIST --> TRIAL_FAIL["Trial incomplete_persistence"]
    FAILURE -->|projection| ROLLBACK["事务回滚<br/>Trial 不得 completed"]
    FAILURE -->|cleanup| PRIMARY{"已有 primary error?"}
    PRIMARY -->|是| NOTE["附加原始 cleanup diagnostic"]
    PRIMARY -->|否| CLEANUP_ERROR["cleanup error 成为失败"]
    EVENT --> FACTS2[("terminal facts")]
    ATTEMPT --> RESULT
```

## 源码锚点

- `perf_benchmark/cli/entrypoint.py`、`perf_benchmark/cli/runtime.py`
- `perf_benchmark/application/__init__.py`、`preparation_execution.py`、`components.py`、`phase_execution.py`
- `perf_benchmark/datasets/pipeline/`
- `perf_benchmark/engine/load_engine.py`
- `perf_benchmark/protocols/`
- `perf_benchmark/results/ingestion.py`、`projection.py`、`run_projection.py`
