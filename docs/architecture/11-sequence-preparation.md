# 准备与规划时序图

## 配置、组件、tokenizer 与模型预检

```mermaid
sequenceDiagram
    autonumber
    participant CLI as cli.runtime
    participant CONFIG as ConfigLoader
    participant GRAPH as ComponentGraph
    participant TOKEN as TokenizerResolver
    participant DATA as PreparationRoute
    participant PLAN as TrialAssembly
    participant MODEL as ProtocolDiscovery

    CLI->>CONFIG: load_effective_config(TOML, --set, direct)
    CONFIG-->>CLI: strict EffectiveConfig
    CLI->>GRAPH: freeze_plugin_registries()
    GRAPH->>GRAPH: load_builtin_plugins and validate slots
    alt composed capability does not require tokenizer
        CLI->>GRAPH: build graph without tokenizer I/O
    else tokenizer required
        CLI->>TOKEN: explicit local or target.model inference
        TOKEN->>TOKEN: HuggingFace -> ModelScope for automatic provider selection
        TOKEN-->>CLI: resolved tokenizer resource identity
        CLI->>GRAPH: build preparation graph
    end
    CLI->>DATA: prepare_dataset with graph.dataset_plan()
    DATA-->>CLI: PreparedDataset
    CLI->>PLAN: prepare_trial_run(selection, frozen ComponentGraph)
    PLAN-->>CLI: SelectionRef + allocations + plan snapshot
    CLI->>MODEL: preflight_model(base_url, model, protocol)
    MODEL-->>CLI: resolved target model
    CLI->>GRAPH: rebuild final graph with final identities
    GRAPH-->>CLI: immutable runtime graph + component_graph_hash
```

## 数据源到 prepared snapshot

```mermaid
sequenceDiagram
    participant APP as Application
    participant LOADER as Native Loader
    participant PROFILE as Dataset Profile
    participant CONSTRUCT as Workload Construction
    participant STORE as CanonicalRecordStore
    participant PREPARED as Canonical Parquet
    participant CACHE as PreparedDatasetCache

    APP->>LOADER: prepare_source(source)
    LOADER-->>APP: source dependencies and provider evidence
    APP->>CACHE: lookup(locator + config + global seed + Profile identity)
    alt cache hit
        CACHE-->>APP: PreparedDatasetRef(cache_status=hit)
    else cache miss
        loop each Arrow Record Batch
            LOADER->>PROFILE: normalize_batch(batch)
            PROFILE-->>CONSTRUCT: canonical records or rejection facts
            opt accepted
                PROFILE->>STORE: append canonical records
            end
        end
        CONSTRUCT->>STORE: write candidates and membership
        STORE->>PREPARED: atomic publish canonical-workload-v3
        PREPARED-->>CACHE: cache immutable artifact reference
        CACHE-->>APP: PreparedDataset(cache_status=miss)
    end
    APP->>PREPARED: read-only Feed later
    APP->>CACHE: release according to reuse/run-scoped policy
```

## Candidate Prepared Dataset v3 发布

```mermaid
sequenceDiagram
    participant PREPARER as DatasetPreparer
    participant LOADER as Loader
    participant PROFILE as Dataset Profile
    participant STORE as PreparedDatasetStore
    participant CONSTRUCT as WorkloadConstructor
    participant V3 as Candidate Prepared Dataset v3

    PREPARER->>LOADER: load complete Dataset Selection Scope in bounded batches
    loop every loaded record
        LOADER->>PROFILE: normalize and validate
        PROFILE-->>STORE: complete Canonical Workload Record or rejection fact
    end
    Note over PREPARER,STORE: any unexpected invalid record aborts before publication
    STORE->>CONSTRUCT: index every canonical record as an independent candidate
    CONSTRUCT-->>STORE: stable identity + one-record membership
    STORE->>V3: atomically publish Parquet records, candidates, membership, facts, schema identity
    V3-->>PREPARER: PreparedDatasetRef(canonical-workload-v3, parquet)
    Note over STORE,V3: no request/session materialization and no later raw-source reopen
```

Selection 后只物化被选中的 Prepared Workload；runtime Feed 不重开源数据或调用 Profile。

## Selection、allocation 与自适应搜索

```mermaid
sequenceDiagram
    autonumber
    participant APP as TrialAssemblyService
    participant SEL as SelectionAssembly
    participant QUERY as DuckDB
    participant ARTIFACT as Selection Parquet
    participant ALLOC as SelectionAllocator
    participant SEARCH as CapacitySearch
    participant EXEC as TrialPhaseExecutor

    APP->>SEL: apply(PreparedDataset, run_id)
    SEL->>QUERY: query canonical Parquet read-only
    SEL->>QUERY: apply fixed Selection Policy in SQL
    QUERY-->>SEL: before/after diagnostics + ranked IDs
    SEL->>ARTIFACT: atomically publish items.parquet + metadata
    ARTIFACT-->>SEL: SelectionRef + selected_ids_hash
    SEL-->>APP: SelectionRef
    APP->>ALLOC: allocate warmup/measured ranges
    ALLOC-->>APP: TrialAllocation + allocation_hash
    alt fixed or single plan
        APP->>EXEC: next PreparedTrial
        EXEC-->>APP: TrialObservation
    else adaptive sweep
        APP->>SEARCH: next_concurrency()
        SEARCH-->>APP: candidate concurrency
        APP->>ALLOC: claim reserved ranks for candidate
        APP->>EXEC: execute repetitions
        EXEC-->>APP: qualified metrics / capacity result
        APP->>SEARCH: record observation
        SEARCH-->>APP: next bracket candidate or complete snapshot
    end
```

源码锚点：`config/loader.py`、`application/components.py`、`application/workload_preparer.py`、
`datasets/preparation/preparer.py`、`datasets/preparation/routes.py`、`application/trial_assembly.py`。
