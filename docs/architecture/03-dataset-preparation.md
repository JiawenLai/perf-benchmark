# 数据准备流程

## 数据源解析

```mermaid
flowchart TD
    DATASET["DatasetConfig"] --> SOURCE{"source kind"}
    SOURCE -->|local path| FORMAT{"format=auto?"}
    FORMAT -->|是| INFER["按目录或文件后缀解析 reader"]
    FORMAT -->|否| EXPLICIT["使用显式 reader kind"]
    SOURCE -->|HuggingFace descriptor| DESCRIPTOR["原子写入 revision-pinned descriptor"]
    DESCRIPTOR --> HUB_READER["HuggingFaceReader.prepare_source"]
    HUB_READER --> HUB_PRIORITY["按显式 Hub priority 尝试"]
    HUB_PRIORITY --> VERIFIED[("Runtime artifact cache<br/>revision + content identity")]
    SOURCE -->|synthetic| SYNTH["SyntheticReader<br/>seed + distributions + assets"]
    INFER --> READER["ResolvedDatasetPlan.reader"]
    EXPLICIT --> READER
    VERIFIED --> READER
    SYNTH --> READER
```

远端资源只在准备期物化，必须绑定声明 revision 与校验后的内容 identity；不会成为运行期隐式网络依赖。

## Tokenizer 解析

```mermaid
flowchart TD
    TOKENIZER{"dataset.tokenizer"}
    TOKENIZER -->|none| NONE["不计数或使用源数据已有 token facts"]
    TOKENIZER -->|local| LOCAL["resolve path -> verified_fingerprint"]
    TOKENIZER -->|auto + model known| MATCH["exact model ID match"]
    TOKENIZER -->|auto + model empty| DEFER["延迟到 model preflight 后"]
    MATCH --> BUNDLED{"bundled exact match?"}
    BUNDLED -->|是| LOCAL
    BUNDLED -->|否| REMOTE["按 Hub priority + pinned revision 下载"]
    REMOTE --> VERIFY["校验选定 tokenizer files 与 generation identity"]
    VERIFY --> CACHE[("Runtime tokenizer cache")]
    DEFER --> ELIGIBILITY{"prepare 后 selection 是否要求精确 token?"}
    ELIGIBILITY -->|是且 prepared token 缺失| FAIL["目标请求前显式失败"]
    ELIGIBILITY -->|否| PREFLIGHT["model preflight -> 重新解析"]
    LOCAL --> COUNTER["TokenCounter binding + fingerprint"]
    CACHE --> COUNTER
    PREFLIGHT --> MATCH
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
    STAGING --> INGEST["stream reader -> normalize -> transforms"]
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
    RAW["RawRecord<br/>source_ref + value"] --> ADAPTER["RecordAdapter.normalize"]
    ADAPTER --> NORMALIZED["NormalizedRequest<ModelInput>"]
    NORMALIZED --> TRANSFORMS["DatasetTransform*<br/>逐条 filter / override"]
    TRANSFORMS -->|None| REJECT["rejected_count"]
    TRANSFORMS --> ROW["normalized_requests row"]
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

## 内存与磁盘上界

```mermaid
flowchart LR
    READER2["streaming reader / record batch"] --> BATCH2["ingest_batch_rows"]
    READER2 --> BYTES["ingest_batch_bytes"]
    BATCH2 --> FLUSH2["SQLite flush"]
    BYTES --> FLUSH2
    FLUSH2 --> DB_LIMIT{"max_work_db_bytes set?"}
    DB_LIMIT -->|是| CHECK["每次关键阶段检查 staging + building 大小"]
    CHECK -->|超限| STORAGE_ERROR["DatasetStorageLimitError"]
    DB_LIMIT -->|否| CONTINUE["继续构建"]
    CHECK -->|未超限| CONTINUE
```

## 源码锚点

- `perf_benchmark/application/dataset_assembly.py`、`tokenization.py`
- `perf_benchmark/datasets/pipeline/__init__.py`、`composition.py`、`builders.py`
- `perf_benchmark/datasets/io/readers.py`、`hub_cache.py`、`synthetic_reader.py`
- `perf_benchmark/datasets/tokenization/`
