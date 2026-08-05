# Selection 配置

`[selection]` 作用于 prepared workload unit。Selector 链只决定哪些 unit 合格及其候选优先级，
Orderer 只决定最终发送顺序，正式数量与多 Trial 分配由 Selection 的独立数量字段描述。

```toml
[selection]
measured_count = 1000
measured_allocation = "disjoint"

[[selection.selectors]]
kind = "input-token-range"
minimum = 128
maximum = 8192

[[selection.selectors]]
kind = "stable-random"
seed = 2024

[[selection.selectors]]
kind = "first"
limit = 1100

[selection.orderer]
kind = "stable-random"
seed = 2024
```

Selector 按声明顺序串行。每步都在 SQLite candidate relation 上执行，记录
`before_count`、`after_count`、Plugin 版本与配置。中间结果小于显式需求时打印告警并
继续完成整条链；最终不足则在任何 HTTP 请求前失败。

## 数量和分配

| 字段 | 默认 | 语义 |
|---|---|---|
| `measured_count` | `"all"` | 每个 Trial 的正式 unit 数，正整数或 `"all"` |
| `measured_count_multiplier` | 空 | Trial 正式数 = 并发数 x 倍数，只用于 fixed-concurrency Sweep |
| `measured_allocation` | `disjoint` | Trial 间正式 unit 是否 `reuse` 或全部不重叠 |

`measured_count` 和 multiplier 互斥。两者都省略时使用 `all`。多 Trial 下
`all + disjoint` 没有明确的分区语义，因此配置校验直接拒绝。

Warmup Unit 先从有序候选集中划出，且整个 Run 内互不重叠；Measured Unit 只能从
剩余数据中分配。因此总需求是 `warmup 总数 + measured 预算`。例如候选集 1000 条、
预热 100 条时，`measured_count="all"` 使用剩余 900 条；写 1000 会在发压前报出总数、
预热需求、正式需求和缺口。

## Selector Plugins

| `kind` | 配置 | 效果 |
|---|---|---|
| `all` | 无 | 保留全部当前候选 |
| `input-token-range` | `minimum` 和/或 `maximum` | 按输入 token 范围过滤 |
| `first` | `limit` | 保留当前关系的前 N 条 |
| `historical-earliest` | `limit` | 按历史开始时间选最早 N 条 |
| `stable-random` | `seed` | 产生稳定随机优先级，不自带数量 |
| `per-group-quota` | `per_group_count`、`group_field`、`seed` | 每用户/分组最多保留 N 个 |

可复现随机选 1000 条通常使用 `stable-random` 后接 `first(limit=...)`。`limit`
必须预留 warmup；若显式 `measured_count=1000` 而某个 `first.limit=500`，Pydantic
每个 Selector 都会完成并记录诊断；中间结果低于完整运行需求时会发出包含
`selection.selectors[index]` 的警告，最终由 Selection allocation 在网络请求前精确报告短缺。

## Orderer Plugins

`preserve`、`historical-start-time`、`stable-random` 以及 `composite`。Composite 通过 `keys`
声明多个排序键，系统最后始终追加 `unit_id` 作为稳定 tie-breaker。Orderer 不能
改变候选集数量。
