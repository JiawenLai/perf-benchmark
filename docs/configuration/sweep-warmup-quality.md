# Trials、Warmup 与 Quality

`trials` 决定做几个实验点，`warmup` 为每个 Trial 规划独立预热数据，`quality`
定义请求 goodput 和 Trial 容量条件。

## Trial Planner

省略 `[trials]` 等价于单 Trial：

```toml
[trials]
kind = "single"
```

Sweep 只支持 `fixed-concurrency` workload：

```toml
[trials]
kind = "sweep"
mode = "fixed"
concurrencies = [1, 2, 4, 8, 16]
length_pairs = [[512, 128], [2048, 256]]
repetitions = 3
repetition_allocation = "same_selection"
```

`concurrencies` 不能重复。`length_pairs` 中的 `[input_tokens, output_tokens]` 保留现有配置
形式：输入 token 是该 Trial 的 Selector 过滤条件，输出 token 只覆盖 warmup 和
measured 请求的 `max_tokens`，绝不过滤数据。未设置输出覆盖时保留数据中原有值。

`repetitions` 默认 `1`。Fixed Sweep 可设置为更大的正整数；每个 length pair 和 concurrency
组合都会生成对应数量的 Trial。`same_selection` 让同一个 point 的 repetitions 复用 measured
rank range，便于横向比较；`disjoint_selection` 为每次 repetition 分配不重叠 measured range。
两种模式都会为每次 repetition 独立保留 warmup。Adaptive Sweep 当前要求 `repetitions = 1`。

每个 Trial 的正式数量不在 `[trials]` 中配置，统一写在 Selection：

```toml
[selection]
measured_count_multiplier = 10
measured_allocation = "disjoint"
```

上例表示并发 `1,2,4,8,16` 分别测 `10,20,40,80,160` 个 unit。这一个倍数
同样适用于 adaptive 过程动态产生的并发点，不需要数组或插值规则。

## Adaptive Sweep

Fixed 和 Adaptive 是同一 Sweep Plugin 的两种 mode：

```toml
[trials]
kind = "sweep"
mode = "adaptive"
concurrencies = [1, 8, 32, 64]
search_method = "binary"
concurrency_tolerance = 1
threshold_tolerance_pct = 5

[selection]
measured_count_multiplier = 10
measured_allocation = "disjoint"

[[quality.capacity]]
metric = "ttft_p95"
operator = "<="
threshold = 1000
```

Adaptive 要求至少两个严格递增的初始并发、`measured_count_multiplier` 和至少
一条 capacity 条件，不能与 length pair 组合。`search_method` 为 `binary` 或
`interpolated`。

所有数据预算在 benchmark target、server diagnostics 和 MySQL 请求前完成。Fixed Sweep 的
精确预算包含每个 length pair、concurrency、repetition 和 warmup；`repetition_allocation`
决定 repetition 的 measured range 是否复用，`selection.measured_allocation` 决定不同 point
之间是否复用。`disjoint` 为 Adaptive 可能的最差搜索路径预留
warmup 与 measured 区间；`reuse` 的 measured 预算为任一可能 Trial 的最大值。未走到
的预留区间保持未使用，不回收给正式数据。

Fixed concurrency 的每个 Trial 至少需要与配置并发相同数量的初始 independent Eligible
Units；fixed active sessions 至少需要与目标相同数量的 Session。即使显式
`selection.measured_count` 更小，也不会绕过这个下限。供给不足会报告 `eligible_count`、
`warmup_reserved`、`measured_reserved`、`required` 和 `configured_target`。

## Warmup Planner

内建策略：

| `kind` | 字段 | 用途 |
|---|---|---|
| `disabled` | 无 | 关闭预热 |
| `request-count` | `count`、`concurrency` | 独立请求按固定数量预热 |
| `request-ratio` | `ratio`、`concurrency` | 独立请求按正式数量比例预热 |
| `first-turn` | `count`、`concurrency` | 会话使用独立 cohort 的首轮预热 |

```toml
[warmup]
kind = "request-count"
count = 100
concurrency = 8
```

未配置 warmup 时，独立请求默认 `request-count/count=1/concurrency=1`；会话默认
`first-turn/count=1/concurrency=1`。Sweep 中每个 Trial 都有自己的预热数据。

Warmup Unit 在整个 Run 内互不重叠，且任何 Warmup Unit 都不能进入任何 Trial 的
measured phase。First-turn 使用独立 Session cohort，完成后丢弃；它的输出不会传入正式
Session context。预热事实以 `phase=warmup` 持久化，但不进入 measured 指标或质量判定；
任一预热请求失败会使当前 Trial 失败。

Ratio 在显式 measured `M` 时使用 `ceil(M * ratio)`。Measured 为 `all` 时，Allocator
选择满足 `M + ceil(M * ratio) <= eligible` 的最大 M。

## Quality

`quality.goodput` 对单个成功请求判定；`quality.sweep_guard` 和 `quality.capacity`
对 Trial 聚合指标判定。每条 criterion 包含 `metric`、`operator` 和非负 `threshold`。

```toml
[quality]
sweep_guard_logic = "all"
capacity_logic = "all"

[[quality.goodput]]
metric = "ttft_ms"
operator = "<="
threshold = 1000

[[quality.sweep_guard]]
metric = "e2e_p99"
operator = "<="
threshold = 30000
```

Goodput 指标支持 `ttft_ms`、`e2e_ms`、`tpot_ms`、`decode_throughput`。Trial 条件支持
throughput 与 TTFT/E2E/TPOT/decode throughput 的 mean/p50/p90/p95/p99 投影。省略 Quality
时不设质量门槛。
