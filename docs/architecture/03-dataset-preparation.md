# 数据准备流程

## Canonical Preparation Route

```mermaid
flowchart TD
    CONFIG["strict Dataset config + global seed"] --> ROUTE["resolve one immutable Preparation Route"]
    ROUTE --> KIND{"route kind"}
    KIND -->|source| LOAD["fixed bounded Dataset Loader"]
    KIND -->|text-token-random / empirical-random| LOAD
    KIND -->|tokenizer-random| GENERATE["canonical generation"]
    LOAD --> PROFILE["one frozen Profile Slot binding"]
    PROFILE --> RECORDS["Canonical Workload Records"]
    GENERATE --> RECORDS
    RECORDS --> CONSTRUCT["fixed Workload Construction"]
    CONSTRUCT --> DATASET[("Prepared Dataset parquet artifacts")]
    DATASET --> SELECT["fixed Selection Policy + derived demand"]
    SELECT --> ALLOC["frozen Trial Allocation"]
    ALLOC --> MATERIALIZE["selected-only workload and media materialization"]
    MATERIALIZE --> WORKLOAD[("Prepared Workload")]
    WORKLOAD --> FEED["bounded application Workload Feed"]
```

Route 只有 source、tokenizer-random、text-token-random、empirical-random 四种内部 variant。
用户配置 `dataset.profile`，不配置 Route、Reader、Normalizer、Builder、Selector 或 Orderer
插件。Profile 通过 `perf_benchmark.dataset_profiles` entry point 发布严格 `ProfileDefinition`。

## Cache 与生命周期

Prepared Dataset cache key 只包含 locator、标准化准备配置、global seed、Profile identity/version
和 preparation contract version。它不 hash 源内容、tokenizer 内容或机器状态。cache 只有
`reuse` 与 `run-scoped`；无 TTL、LRU、后台清理或历史 artifact fallback。不完整 artifact 会被
删除并重建。

## 有界执行

- Loader batch、文件窗口、provider buffer 与读取并发由 `memory_budget_mb` 推导。
- Profile 只能收到宿主拥有的有界 Arrow batch。
- Selection 在轻量 candidates 上执行；token facts 仅在 token policy 需要时全量生成。
- 媒体只为最终选中 candidates 本地化；runtime 不下载或转码媒体。
- Prepared Workload feed 同时受 unit/byte 上限约束，DuckDB/Arrow 工作不阻塞 event loop。
- HTTP connection 和 result fact ingestion queue 使用冻结的显式上限。

## Local qualification

Ticket 21 本机 gate 使用 canonical path 准备 4,000 条记录：峰值 RSS `144.97 MiB`，首次准备
`27.07 s`，cache hit `1.07 ms`，artifact identity 相同。另有本地 gate 覆盖一个约 1M-token
请求只保留 canonical input 与一份 JSON wire body，以及 1,000 个并发 producer 对 64 项事实
队列的 backpressure。真实模型与 AI Gateway E2E 仍是可选外部证据。

源码锚点：`application/workload_preparer.py`、`application/workload_feed.py`、
`datasets/preparation/preparer.py`、`loaders.py`、`profiles.py`、`selection.py`、
`prepared_workload.py`。
