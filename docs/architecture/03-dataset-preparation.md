# 数据准备流程

## 数据源解析

```mermaid
flowchart TD
    PATH["dataset.path"] --> LOCATOR{"existing local path?"}
    LOCATOR -->|yes| LOCAL{"directory layout or suffix"}
    LOCAL -->|save_to_disk| HF_LOCAL["datasets.load_from_disk"]
    LOCAL -->|Hub snapshot| SDK_LOCAL["HuggingFace SDK -> ModelScope SDK"]
    LOCAL -->|standard files| FORMAT["recursive bounded format loader"]
    LOCATOR -->|no, strict namespace/name| HUB["HuggingFace -> ModelScope"]
    HUB --> COMMIT["resolve current immutable commit"]
    COMMIT --> SDK_STREAM["official SDK streaming batches"]
    LOCATOR -->|neither| FAIL["local path guidance error"]
    GENERATION["dataset.generation"] --> SYNTH["source-free, token-corpus, or empirical"]
    HF_LOCAL --> BATCH["Arrow Record Batch"]
    SDK_LOCAL --> BATCH
    FORMAT --> BATCH
    SDK_STREAM --> BATCH
    SYNTH --> BATCH
```

Hub 默认版本允许移动，但每次 prepare 都记录实际 commit；不会把官方 SDK 数据重写成 JSONL。

## Tokenizer 解析

```mermaid
flowchart TD
    REQUIREMENT{"composed capability requires tokenizer?"}
    REQUIREMENT -->|no| NONE["do not validate or open tokenizer"]
    REQUIREMENT -->|yes, explicit path| LOCAL["verify local fingerprint"]
    REQUIREMENT -->|yes, omitted| MODEL["infer from target.model"]
    MODEL --> HUB["HuggingFace -> ModelScope"]
    HUB -->|success| CACHE["verified runtime cache + resolved commit"]
    HUB -->|offline or unavailable| BUNDLED["verified repository/tokenizer match"]
    BUNDLED -->|no exact match| FAIL["require explicit local path"]
    LOCAL --> COUNTER["TokenCounter binding + fingerprint"]
    CACHE --> COUNTER
    BUNDLED --> COUNTER
```

Tokenizer 无法确认时不得猜测相近模型。

## DatasetPipeline.prepare

```mermaid
flowchart TD
    START["prepare(source, config)"] --> EXISTS{"source exists?"}
    EXISTS -->|否| FAIL_SOURCE["ValueError"]
    EXISTS -->|是| PRE_SOURCE["reader.prepare_source if supported"]
    PRE_SOURCE --> HASHES["source_hash + pipeline_hash"]
    HASHES --> SNAPSHOT["derive snapshot_id"]
    SNAPSHOT --> POLICY{"cache_policy=reuse?"}
    POLICY -->|是| MAINTAIN["expire TTL + prune LRU"]
    POLICY -->|否| UNIQUE["append random build suffix"]
    MAINTAIN --> HIT{"prepared DB exists?"}
    HIT -->|是| LOAD["load manifest + touch mtime<br/>cache_status=hit"]
    HIT -->|否| SPACE["check free space / max_work_db_bytes"]
    UNIQUE --> SPACE
    SPACE --> STAGING[("temporary staging SQLite")]
    STAGING --> INGEST["stream reader -> normalize"]
    INGEST --> BATCH{"rows or bytes limit reached?"}
    BATCH -->|是| FLUSH["executemany + commit + size check"]
    FLUSH --> INGEST
    BATCH -->|source exhausted| INDEX["flush tail + create staging indexes"]
    INDEX --> BUILD[("temporary prepared-building SQLite")]
    BUILD --> BUILDER["WorkloadBuilder.build<br/>request or conversation/turn"]
    BUILDER --> MANIFEST["write manifest + sampled issues"]
    MANIFEST --> COMMIT["commit + close"]
    COMMIT --> PUBLISH["os.replace -> prepared-<snapshot>.db"]
    PUBLISH --> PRUNE["prune LRU excluding published snapshot"]
    PRUNE --> MISS["PreparedDataset cache_status=miss"]
    STAGING -. "finally" .-> CLEAN["close + remove temporary DBs"]
    BUILD -. "failure/finally" .-> CLEAN
```

## 单条记录到 prepared unit

```mermaid
flowchart LR
    RAW["Arrow Record Batch<br/>raw_json + source_ref"] --> NORMALIZER["Record Normalizer.normalize_batch"]
    NORMALIZER --> NORMALIZED["NormalizedRequest<ModelInput>"]
    NORMALIZED --> ROW["normalized_requests row"]
    ROW --> STAGING[("staging SQLite")]
    STAGING --> BUILDER{"WorkloadBuilder"}
    BUILDER -->|independent| REQUEST["workload_units kind=request<br/>request_json"]
    BUILDER -->|conversation| CONVERSATION["workload_units kind=conversation"]
    CONVERSATION --> TURNS["workload_turns<br/>ordered Turn rows"]
    REQUEST --> PREPARED[("prepared SQLite")]
    TURNS --> PREPARED
```

## Prepared snapshot 生命周期

```mermaid
stateDiagram-v2
    [*] --> resolving: 计算 source/pipeline identity
    resolving --> cache_hit: reuse 且完整 snapshot 存在
    resolving --> building: cache miss 或 run-scoped
    building --> published: manifest commit 后原子 replace
    building --> failed: reader / normalize / build / storage failure
    failed --> cleaned: 删除 staging 与 building DB
    cache_hit --> retained: release under reuse policy
    published --> retained: release under reuse policy
    published --> removed: release under run-scoped policy
    cache_hit --> [*]
    retained --> [*]
    removed --> [*]
    cleaned --> [*]
```

## Candidate Prepared Dataset v2（迁移路径）

```mermaid
flowchart TD
    SCOPE["complete Dataset Selection Scope"] --> LOAD["bounded Loader batches"]
    LOAD --> NORMALIZE["Record Normalizer<br/>full-scope validation"]
    NORMALIZE --> RECORDS[("canonical_records<br/>complete Canonical Workload Records")]
    RECORDS --> INDEX["WorkloadConstructor<br/>independent candidate indexing"]
    INDEX --> CANDIDATES[("workload_candidates<br/>stable candidate identity + selection facts")]
    INDEX --> MEMBERS[("candidate_records<br/>ordered record membership")]
    RECORDS --> FACTS[("preparation facts + bounded rejection sample")]
    CANDIDATES --> V2["PreparedDatasetRef<br/>canonical-workload-v2 / sqlite"]
    MEMBERS --> V2
    RECORDS --> V2
    FACTS --> V2
    IDENTITY["embedded schema identity<br/>canonical-workload-v2 / sqlite"] --> V2
    NORMALIZE -->|"any unexpected invalid record"| FAIL["fail; publish no partial artifact"]
    V2 -. "read records/candidates after source removal" .-> INSPECT["candidate inspection / later materialization"]
```

v2 是带内嵌 schema identity 的 Selection-independent candidate universe，不写入
`request_json`、`workload_units` 或 `workload_turns`。当前 runnable path 仍由上述
`DatasetPipeline.prepare` 生成 legacy production
representation；两种 artifact 在调用方迁移期间并存，而不在 candidate publication 中提前
物化可请求 workload。`DatasetPreparer` 的 Session 路径在 conversation candidate 迁移前继续
发布 `canonical-workload-v1 / jsonl`，不会被错误标记成 independent v2 candidate universe。

## 内存与磁盘上界

```mermaid
flowchart LR
    READER2["streaming reader / record batch"] --> BUDGET2["memory_budget_mb-derived batch"]
    READER2 --> WINDOW2["memory_budget_mb-derived file window"]
    BUDGET2 --> FLUSH2["SQLite flush"]
    WINDOW2 --> FLUSH2
    FLUSH2 --> DB_LIMIT{"max_work_db_bytes set?"}
    DB_LIMIT -->|是| CHECK["每次关键阶段检查 staging + building 大小"]
    CHECK -->|超限| STORAGE_ERROR["DatasetStorageLimitError"]
    DB_LIMIT -->|否| CONTINUE["继续构建"]
    CHECK -->|未超限| CONTINUE
```

## 源码锚点

- `perf_benchmark/application/dataset_assembly.py`、`tokenization.py`
- `perf_benchmark/datasets/pipeline/__init__.py`、`composition.py`、`builders.py`
- `perf_benchmark/datasets/preparation/__init__.py`、`construction.py`、`preparer.py`
- `perf_benchmark/datasets/io/readers.py`、`hub_cache.py`、`synthetic_reader.py`
- `perf_benchmark/datasets/tokenization/`
