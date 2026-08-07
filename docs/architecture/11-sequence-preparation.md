# 准备与规划时序图

## 配置、组件、tokenizer 与模型预检

```mermaid
sequenceDiagram
    autonumber
    participant CLI as cli.runtime
    participant CONFIG as ConfigLoader
    participant GRAPH as ComponentGraph
    participant TOKEN as TokenizerResolver
    participant DATA as DatasetPipeline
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
        TOKEN->>TOKEN: HuggingFace -> ModelScope -> verified bundled fallback
        TOKEN-->>CLI: tokenizer fingerprint
        CLI->>GRAPH: build preparation graph
    end
    CLI->>DATA: prepare_dataset with graph.dataset_plan()
    DATA-->>CLI: PreparedDataset
    CLI->>PLAN: prepare_trial_run(selection, frozen ComponentGraph)
    PLAN-->>CLI: SelectionRef + allocations + plan snapshot
    CLI->>MODEL: preflight_model(base_url, model, protocol)
    MODEL-->>CLI: resolved target model
    CLI->>GRAPH: rebuild final graph with final identities
    GRAPH-->>CLI: immutable runtime graph + manifest_hash
```

## 数据源到 prepared snapshot

```mermaid
sequenceDiagram
    participant APP as Application
    participant LOADER as Native Loader
    participant NORMALIZER as Record Normalizer
    participant BUILDER as WorkloadBuilder
    participant STAGING as StagingSQLite
    participant PREPARED as PreparedSQLite
    participant CACHE as RuntimeCache

    APP->>LOADER: prepare_source(source)
    LOADER-->>APP: source dependencies / loader fingerprint
    APP->>CACHE: lookup(source_hash + pipeline_hash)
    alt cache hit
        CACHE-->>APP: prepared DB + manifest(cache_status=hit)
    else cache miss
        APP->>STAGING: initialize bounded staging DB
        loop each Arrow Record Batch
            LOADER->>NORMALIZER: normalize_batch(batch)
            NORMALIZER-->>LOADER: normalized batch or rejection
            opt accepted
                LOADER->>STAGING: append normalized rows
            end
        end
        STAGING->>STAGING: flush by rows/bytes and create indexes
        STAGING->>BUILDER: build(staging, prepared-building)
        BUILDER->>PREPARED: write workload_units and workload_turns
        PREPARED->>PREPARED: write manifest and issue samples
        PREPARED-->>CACHE: atomic replace published snapshot
        CACHE-->>APP: PreparedDataset(cache_status=miss)
    end
    APP->>PREPARED: read-only Feed later
    APP->>CACHE: release according to reuse/run-scoped policy
```

## Candidate Prepared Dataset v2 发布

```mermaid
sequenceDiagram
    participant PREPARER as DatasetPreparer
    participant LOADER as Loader
    participant PROFILE as Record Normalizer
    participant STORE as PreparedDatasetStore
    participant CONSTRUCT as WorkloadConstructor
    participant V2 as Candidate Prepared Dataset v2

    PREPARER->>LOADER: load complete Dataset Selection Scope in bounded batches
    loop every loaded record
        LOADER->>PROFILE: normalize and validate
        PROFILE-->>STORE: complete Canonical Workload Record or rejection fact
    end
    Note over PREPARER,STORE: any unexpected invalid record aborts before publication
    STORE->>CONSTRUCT: index every canonical record as an independent candidate
    CONSTRUCT-->>STORE: stable identity + one-record membership
    STORE->>V2: atomically publish records, candidates, membership, facts, schema identity
    V2-->>PREPARER: PreparedDatasetRef(canonical-workload-v2, sqlite)
    Note over STORE,V2: no request/session materialization and no later raw-source reopen
```

v2 在迁移期间与 legacy runnable Prepared SQLite 并存；现有 Feed 仍使用 legacy artifact，
直到 Selection 后 materialization 和 Prepared Workload 调用方完成迁移。Session preparation
在 conversation candidate ticket 完成前仍发布可由 `CanonicalRecordStore` 重开的 v1 JSONL。

## Selection、allocation 与自适应搜索

```mermaid
sequenceDiagram
    autonumber
    participant APP as TrialAssemblyService
    participant SEL as SelectionAssembly
    participant DB as SelectionSQLite
    participant ALLOC as SelectionAllocator
    participant SEARCH as CapacitySearch
    participant EXEC as TrialPhaseExecutor

    APP->>SEL: apply(PreparedDataset, run_id)
    SEL->>DB: attach prepared DB read-only
    loop ordered selectors
        SEL->>DB: transform candidates table in SQL
        DB-->>SEL: before/after diagnostics
    end
    SEL->>DB: orderer writes selection_items(rank)
    SEL->>DB: validate set + selected_ids_hash
    DB-->>SEL: SelectionManifest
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

源码锚点：`config/loader.py`、`application/components.py`、`application/dataset_assembly.py`、
`application/tokenization.py`、`datasets/pipeline/__init__.py`、`application/trial_assembly.py`。
