# Selection 与 Trial 规划

## 单一 Selection 模块

```mermaid
flowchart TD
    PREPARED[("Prepared Dataset<br/>Canonical Records + Candidates")] --> POLICY["Selection Policy<br/>predicates / order / quotas / seed / pool cap"]
    TRIALS["Trial descriptions + warmup"] --> DEMAND["Selection Demand<br/>reuse / disjoint / adaptive envelope"]
    POLICY --> SELECT["Selection Engine"]
    DEMAND --> SELECT
    SELECT --> SHORT{"Candidate supply >= Demand?"}
    SHORT -->|否| FAIL["Prepared Workload 前失败<br/>required / available / shortfall"]
    SHORT -->|是| RANKS[("Immutable Selection<br/>Candidate IDs + ranks + hash")]
    RANKS --> ALLOC["Selection Allocator<br/>warmup/measured rank windows"]
    ALLOC --> BUILD["Workload Construction<br/>只处理 selected Candidates"]
    BUILD --> WORKLOAD[("Prepared Workload<br/>protocol-independent request/session inputs")]
```

Policy 和 Demand 是唯一 Selection 接口。实现可用 SQLite、streaming top-K 或有界堆，但不暴露
独立 Orderer/Selector 执行缝隙，也不让 selector limit 重复 Trial 数量权威。

## 精确事实与重型处理

```mermaid
flowchart LR
    POLICY["Selection Policy"] --> NEED{"需要当前 tokenizer 的精确事实?"}
    NEED -->|是| TOKEN_INDEX[("Candidate Token Index<br/>完整 Candidate universe")]
    NEED -->|否| SELECT["Selection"]
    TOKEN_INDEX --> SELECT
    SELECT --> MATERIALIZE["selected-only tokenization<br/>media localization<br/>request/session/turn materialization"]
    MATERIALIZE --> WORKLOAD[("Prepared Workload")]
```

## Fixed 与 Adaptive allocation

```mermaid
flowchart TD
    DESCRIPTIONS["TrialDescription*"] --> WARMUP["WarmupDemand*"]
    DESCRIPTIONS --> DESCRIPTORS["TrialDescriptor*<br/>concurrency + reuse groups"]
    WARMUP --> ALLOCATOR["SelectionAllocator"]
    DESCRIPTORS --> ALLOCATOR
    RULES["measured count/multiplier<br/>reuse/disjoint"] --> ALLOCATOR
    ALLOCATOR --> WINDOWS["immutable RankRange<br/>Candidate ID hashes"]
    ADAPTIVE["AdaptiveBudgetEnvelope"] --> POOL["reserved rank pool"]
    POOL --> WINDOWS
```

Fixed Sweep 的 Trials 可共享同一个 Prepared Workload，但持有不同的冻结 rank window。Adaptive
Run 在请求流量前预留最坏路径 envelope；运行时只能 claim 已预留窗口，不能重新 Selection。

## 源码锚点

- `perf_benchmark/datasets/preparation/selection.py`
- `perf_benchmark/datasets/preparation/token_index.py`
- `perf_benchmark/datasets/pipeline/allocation.py`
- `perf_benchmark/application/selection_assembly.py`
- `perf_benchmark/application/trial_assembly.py`
- `perf_benchmark/core/adaptive_budget.py`
