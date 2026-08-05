# Selection 与 Trial 规划

## 磁盘支持的 Selection 链

```mermaid
flowchart TD
    PREPARED[("Prepared SQLite workload_units")] --> INIT["创建 selection DB<br/>ATTACH prepared read-only source"]
    INIT --> CANDIDATES[("TEMP candidates<br/>unit_id + selector_rank + sample_key")]
    CANDIDATES --> MIN_TURNS{"minimum_turns > 1?"}
    MIN_TURNS -->|是| FILTER_TURNS["删除 turn_count 不足的 unit"]
    MIN_TURNS -->|否| CHAIN["Selector chain"]
    FILTER_TURNS --> CHAIN
    CHAIN --> SELECTOR["重命名 candidates -> selector_input<br/>创建 eligible_units view"]
    SELECTOR --> APPLY["Plugin 在 SQL 中写新 candidates"]
    APPLY --> DIAG["记录 before_count / after_count"]
    DIAG --> MORE{"还有 Selector?"}
    MORE -->|是| SELECTOR
    MORE -->|否| ORDERER["Orderer 写 selection_items rank"]
    ORDERER --> SET_CHECK["验证 Orderer 未增删候选集合"]
    SET_CHECK --> DIGEST["stream rank -> selected_ids_hash"]
    DIGEST --> MANIFEST["SelectionManifest<br/>bindings + diagnostics + identity"]
    MANIFEST --> COMMIT[("Frozen Selection SQLite")]
    APPLY -->|候选不足| WARN["记录完整 diagnostics 后<br/>由 allocation 精确失败"]
    WARN --> MORE
```

候选 ID 不会整体加载到 Python；Selector 链和最终排序均在 SQLite 中完成。

## Selection identity

```mermaid
flowchart LR
    SNAPSHOT["prepared snapshot_id"] --> ID["Selection identity"]
    SELECTORS["ordered selector bindings + configs"] --> ID
    ORDERER["orderer binding + config"] --> ID
    SEED["stable seed / sample_key semantics"] --> ID
    ITEMS["ranked selected unit IDs"] --> HASH["selected_ids_hash"]
    ID --> MANIFEST2["SelectionManifest"]
    HASH --> MANIFEST2
    MANIFEST2 --> REF["SelectionRef<br/>prepared URI + selection URI"]
```

## Trial demand 与 allocation

```mermaid
flowchart TD
    DESCRIPTIONS["TrialDescription*<br/>workload / length pair / repetition"] --> WARMUP["WarmupPlanner.plan per Trial"]
    WARMUP --> DEMAND["WarmupDemand"]
    DESCRIPTIONS --> DESCRIPTOR["TrialDescriptor<br/>concurrency / reuse group"]
    CONFIG["selection measured_count<br/>or measured_count_multiplier"] --> ALLOCATOR["SelectionAllocator"]
    POLICY["measured_allocation<br/>reuse or disjoint"] --> ALLOCATOR
    DEMAND --> ALLOCATOR
    DESCRIPTOR --> ALLOCATOR
    SELECTION["eligible selected_count"] --> ALLOCATOR
    ALLOCATOR --> EXACT{"eligible >= required?"}
    EXACT -->|否| FAIL["目标网络 I/O 前失败<br/>报告 eligible / required / shortfall"]
    EXACT -->|是| RANGES["每 Trial warmup/measured RankRange"]
    RANGES --> HASHES["查询 rank IDs<br/>warmup_ids_hash + measured_ids_hash"]
    HASHES --> ALLOC_HASH["allocation_hash"]
    ALLOC_HASH --> PLANS["ExecutableTrialPlan*"]
```

## warmup 与 measured 隔离

```mermaid
flowchart LR
    RANKS["Selection ranks"] --> WARMUP_RANGE["Warmup range"]
    RANKS --> MEASURED_RANGE["Measured range"]
    WARMUP_RANGE --> DISJOINT{"与任何 measured range 相交?"}
    DISJOINT -->|是| ERROR["allocation invariant failure"]
    DISJOINT -->|否| WARMUP_FEED["isolated warmup feed"]
    MEASURED_RANGE --> POLICY2{"measured allocation policy"}
    POLICY2 -->|reuse| SHARED["不同 Trial 可复用同一 measured ranks"]
    POLICY2 -->|disjoint| SEPARATE["每个 Trial 消费独立 ranks"]
    WARMUP_FEED --> FACT["warmup facts<br/>不进入 measured 主指标"]
```

## 单 Trial 与固定 sweep

```mermaid
flowchart TD
    PLANNER{"trial planner"}
    PLANNER -->|single| SINGLE["run-trial-0001<br/>原 workload"]
    PLANNER -->|sweep fixed| PAIRS["遍历 length_pairs 或 none"]
    PAIRS --> CONCURRENCY["遍历 concurrencies"]
    CONCURRENCY --> POINT["创建稳定 point_id"]
    POINT --> REPEAT["创建 repetition 1..N"]
    REPEAT --> DESCRIPTION["TrialDescription<br/>concurrency + input/output condition"]
    DESCRIPTION --> FILTER{"指定 input_tokens?"}
    FILTER -->|是| POINT_SELECTION["为 length pair 创建精确 selector view"]
    FILTER -->|否| BASE_SELECTION["使用基础 Selection"]
    POINT_SELECTION --> ALLOC["allocate exact ranks"]
    BASE_SELECTION --> ALLOC
```

## 自适应 sweep

```mermaid
flowchart TD
    ADAPTIVE["adaptive Sweep config"] --> BUDGET["calculate_adaptive_budget<br/>最坏搜索路径 + warmup + repetitions"]
    BUDGET --> BASE_SELECT["一次冻结足够大的 Selection"]
    BASE_SELECT --> POOL["私有 adaptive claim cursor<br/>预留 warmup/measured ranks"]
    SEEDS["ordered concurrency seeds"] --> SEARCH["CapacitySearch.next_concurrency"]
    SEARCH --> NEXT{"有下一个 concurrency?"}
    NEXT -->|否| DONE["CapacitySearchSnapshot<br/>maximum acceptable concurrency"]
    NEXT -->|是| CLAIM["pool.claim<br/>确定本 Trial rank ranges"]
    CLAIM --> TRIAL["执行 repetition Trial"]
    TRIAL --> AGG["聚合 repetition qualification"]
    AGG --> OBS["TrialObservation<br/>capacity + guard + metrics + qualified"]
    OBS --> RECORD["CapacitySearch.record"]
    RECORD --> BRACKET{"已有 pass/fail bracket?"}
    BRACKET -->|否| SEARCH
    BRACKET -->|是| CANDIDATE["binary midpoint 或 metric interpolation"]
    CANDIDATE --> SEARCH
    OBS -->|unqualified| STOP["搜索结果为 unknown<br/>不推断容量"]
    STOP --> DONE
```

自适应搜索只决定下一项执行哪一个已批准 concurrency；它不能在 runtime 中重新选择数据或替换 policy。

## 规划对象关系

```mermaid
flowchart LR
    CONFIG2["selection + frozen planner bindings"] --> SERVICE["TrialAssemblyService"]
    SERVICE --> DESC["TrialDescription"]
    SERVICE --> WP["WarmupPlan"]
    PREP[("PreparedDataset")] --> SELECT_SERVICE["SelectionAssemblyService"]
    SELECT_SERVICE --> REF2["SelectionRef"]
    DESC --> ALLOCATION["TrialAllocation"]
    WP --> ALLOCATION
    REF2 --> ALLOCATION
    ALLOCATION --> EXEC["ExecutableTrialPlan"]
    EXEC --> ENTRY["PreparedTrial<br/>plan + SelectionRef"]
    ENTRY --> CURSOR["PreparedTrialRun.next_entry"]
```

## 源码锚点

- `perf_benchmark/application/selection_assembly.py`
- `perf_benchmark/datasets/pipeline/selection_plugins.py`、`selection_artifacts.py`
- `perf_benchmark/datasets/pipeline/allocation.py`
- `perf_benchmark/application/trial_assembly.py`、`tuner.py`
- `perf_benchmark/core/adaptive_budget.py`
