# Selection 配置

`[selection]` 是固定 Selection Policy。它在 Prepared Dataset candidates 上按 input token
范围和每用户配额过滤，并以稳定的 source order 排序；正式数量和 Trial 分配由 `[trials]` 统一描述。

```toml
[selection]
minimum_input_tokens = 128
maximum_input_tokens = 8192
user_quota = 100
```

固定策略在 SQLite candidate relation 上执行，并记录 eligible 数量、策略 identity 与诊断。
最终候选不足会在任何 HTTP 请求、媒体物化或 request materialization 前失败。

## 数量和分配

| 字段 | 默认 | 语义 |
|---|---|---|
| `trials.measured_candidates_count` | 必填 | 每个 Trial 的正式 unit 数，正整数或 `"xN"` |
| `trials.allocation.points` | `reuse` | 不同 Trial point 是否复用 candidate |
| `trials.allocation.repetitions` | `disjoint` | 同一点 repetitions 是否复用 candidate |

`xN` 表示 candidate demand 是当前 Trial concurrency 的 N 倍。Allocation 必须在准备期冻结；
candidate 不足时按 `trials.allocation.on_exhaustion` 选择 `fail` 或有界 `cycle`。

Warmup Unit 先从有序候选集中划出，且整个 Run 内互不重叠；Measured Unit 只能从
剩余数据中分配。因此总需求是 `warmup 总数 + measured 预算`。例如候选集 1000 条、
预热 100 条且正式需求为 1000 条时，会在发压前报出总数、
预热需求、正式需求和缺口。

Selection 没有 Plugin、Selector 链或 Orderer 配置。需要 token 条件时才会为完整 candidate
universe 建立 token index；没有 token 条件时不打开 tokenizer。任一 Trial 的 warmup 与 measured
demand 都在媒体和 request materialization 前冻结并校验短缺。
