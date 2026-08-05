# 离线命令流程

## 离线命令分发

```mermaid
flowchart TD
    CLI["perf-benchmark command"] --> COMMAND{"command"}
    COMMAND -->|stats| STATS["准备 run-scoped dataset -> bounded analysis"]
    COMMAND -->|normalize| NORMALIZE["prepare -> stream canonical OpenAI messages JSONL"]
    COMMAND -->|profile-generation| PROFILE["prepare -> reservoir/profile -> JSON"]
    COMMAND -->|convert-longbench| LONGBENCH["stream/filter long context records"]
    COMMAND -->|convert-zhuge-loogle| ZHUGE["convert / optional merge / disk deduplicate"]
    COMMAND -->|profile-system-prompts| SYS_PROFILE["scan sources -> prompt distribution"]
    COMMAND -->|match-system-prompts| SYS_MATCH["seeded prompt replacement"]
    COMMAND -->|resample-xlsx| RESAMPLE["seeded row resampling + jitter"]
    COMMAND -->|run-plan| RUN_PLAN["sequential run/export jobs"]
    COMMAND -->|discover-comparisons| DISCOVER["query result DB -> plan file"]
    COMMAND -->|schema| SCHEMA["Pydantic JSON schema"]
```

## stats

```mermaid
flowchart TD
    INPUT{"--config or --dataset-path"}
    INPUT -->|config| CONFIG["load EffectiveConfig<br/>resolve tokenizer"]
    INPUT -->|dataset path| STANDALONE["construct strict DatasetConfig<br/>infer independent vs Session workload"]
    CONFIG --> PREPARE["prepare_dataset cache_policy=run-scoped"]
    STANDALONE --> PREPARE
    PREPARE --> DB[("temporary prepared SQLite")]
    DB --> CURSOR["ordered workload_units cursor"]
    CURSOR --> RESERVOIRS["fixed-size seeded reservoirs<br/>input/output/turns/system length"]
    RESERVOIRS --> SUMMARY["count/min/max/mean/p50/p90/p99"]
    SUMMARY --> JSON["stdout JSON"]
    SUMMARY --> HTML{"--output and not --no-html?"}
    HTML -->|是| REPORT["HTML stats report"]
    HTML -->|否| RELEASE["release run-scoped prepared DB"]
    REPORT --> RELEASE
```

全量只维护计数、总和、min/max 和固定大小 reservoir；不会把所有长度样本载入内存。

## normalize

```mermaid
flowchart TD
    CONFIG2["load EffectiveConfig"] --> PREP["prepare canonical dataset"]
    PREP --> ROWS["ordered prepared workload cursor"]
    ROWS --> OPTIONS["assign token name / skip tools / desensitize system / limit"]
    OPTIONS --> RECORD["convert each unit to OpenAI messages record"]
    RECORD --> WRITE["stream JSONL output"]
    WRITE --> RELEASE2["release prepared snapshot"]
```

## generation profile

```mermaid
flowchart TD
    CONFIG3["EffectiveConfig"] --> TOKEN{"explicit tokenizer path?"}
    TOKEN -->|是| FINGERPRINT["verified local fingerprint + counter"]
    TOKEN -->|否| RESOLVE["resolve dataset tokenizer or none"]
    FINGERPRINT --> PREP2["prepare run-scoped dataset"]
    RESOLVE --> PREP2
    PREP2 --> CURSOR2["stream prepared workload units"]
    CURSOR2 --> SHAPES["bounded Counter of observed input/output shapes"]
    CURSOR2 --> SAMPLE["seeded fixed-size reservoirs"]
    SHAPES --> PROFILE2["schema v1 profile<br/>source hash + tokenizer identity + distributions"]
    SAMPLE --> PROFILE2
    PROFILE2 --> ATOMIC["write output JSON"]
    ATOMIC --> RELEASE3["release prepared snapshot"]
```

## 数据转换工具族

```mermaid
flowchart LR
    SOURCE["source files / directory / XLSX"] --> TOOL{"tool"}
    TOOL -->|LongBench| FILTER["length filter + template mapping"]
    TOOL -->|Zhuge/Loogle| CONVERT["schema convert + optional disk dedupe"]
    TOOL -->|system profile| SQLITE["temporary SQLite counts + bounded samples"]
    TOOL -->|system match| SEEDED["seeded weighted choice"]
    TOOL -->|XLSX resample| XLSX["seeded row choice + bounded jitter"]
    FILTER --> OUTPUT["new offline artifact"]
    CONVERT --> OUTPUT
    SQLITE --> OUTPUT
    SEEDED --> OUTPUT
    XLSX --> OUTPUT
```

这些命令只处理用户指定输出，不修改 prepared/result facts；seeded 命令把 seed 作为结果可复现条件。

## run-plan

```mermaid
flowchart TD
    FILE["JSON plan file"] --> VALIDATE["validate non-empty jobs list"]
    VALIDATE --> NEXT["job in listed order"]
    NEXT --> KIND{"command"}
    KIND -->|run| PATH["resolve config relative to plan file"]
    PATH --> EFFECTIVE["load config + job --set overrides"]
    EFFECTIVE --> DRY{"dry-run?"}
    DRY -->|否| RUN["await run_benchmark"]
    DRY -->|是| RECORD["record validated job only"]
    KIND -->|export| ARGV["parse with canonical export parser"]
    ARGV --> DRY2{"dry-run?"}
    DRY2 -->|否| EXPORT["run_export in worker thread"]
    DRY2 -->|是| RECORD
    RUN --> RECORD
    EXPORT --> RECORD
    RECORD --> MORE{"more jobs?"}
    MORE -->|是| NEXT
    MORE -->|否| JSON["print completed job summary"]
```

run-plan 是顺序执行器；前一 job 失败会阻止后续 job，不隐式并发，也不吞掉异常。

## comparison discovery

```mermaid
flowchart TD
    DB["canonical result DB"] --> QUERY["discover eligible focus/baseline Run pairs"]
    CONFIG["focus backend + baseline backend + report dir"] --> QUERY
    QUERY --> PLAN["deterministic run/export job plan"]
    PLAN --> OUTPUT["write requested plan JSON"]
    OUTPUT --> RUN_PLAN2["later run-plan can execute exports"]
```

## 源码锚点

- `perf_benchmark/cli/runtime.py`
- `perf_benchmark/cli/commands/dataset_commands.py`、`dataset_tools.py`
- `perf_benchmark/cli/commands/dataset_stats.py`、`generation_profile.py`
- `perf_benchmark/cli/commands/run_plan.py`、`comparison_discovery.py`
- `perf_benchmark/generation/profile.py`、`distributions.py`
- `perf_benchmark/config/schema_export.py`
