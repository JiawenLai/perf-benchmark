# Trials、Warmup 与 Quality

`trials` 决定做几个实验点，`warmup` 为每个 Trial 规划独立预热数据，`quality`
定义请求 goodput 和 Trial 容量条件。

## Trial Planner

省略 `[trials]` 等价于单 Trial：

```toml
[trials]
kind = "single"
# output_tokens = 128
```

`single.output_tokens` 可在发送阶段统一覆盖请求的生成上限。它不会修改 prepared
dataset，也不会进入 Loader/Profile/Construction 数据准备链。

Sweep 只支持 `fixed-concurrency` workload：

```toml
[trials]
kind = "sweep"
mode = "fixed"
concurrencies = [1, 2, 4, 8, 16]
output_tokens = 128
repetitions = 3
min_valid_repetitions = 3
repetition_allocation = "same_selection"
```

`sweep.output_tokens` 与 single Trial 一样，只在发送阶段统一覆盖所有 warmup 和 measured
请求的生成上限，不修改 prepared dataset。`concurrencies` 不能重复。

需要按输入长度建立多个实验点时，可以改用 `length_pairs`：

```toml
[trials]
kind = "sweep"
mode = "fixed"
concurrencies = [1, 2, 4, 8, 16]
length_pairs = [[512, 128], [2048, 256]]
```

`length_pairs` 中的 `[input_tokens, output_tokens]` 保留现有配置形式：输入 token 是该
Trial 的 Selection Policy 条件，输出 token 只覆盖请求的生成上限，绝不过滤数据。
`output_tokens` 与 `length_pairs` 互斥；两者均未设置时保留数据中原有值。

每个 sweep point 默认运行 3 次，至少 3 次有效 repetition 才能成为有效 capacity/sweep 点。
`same_selection` 复用正式数据以提高横向可比性；`disjoint_selection` 为每次 repetition 分配
不同正式区间，并在发压前完成全部预算校验。点级主值为 median，同时保存 mean、MAD、CV、
min/max 和双侧 10% trimmed mean；至少 5 次有效运行时还保存 deterministic bootstrap median CI。
失败或 occupancy/client-health 不合格的 repetition 保留 Trial 事实，但不进入性能聚合。
有效数量按 metric 独立计算：某个 metric 少于 `min_valid_repetitions` 时持久化为
`unavailable/insufficient_metric_samples`，不会用 0 或其他 metric 的样本数替代。

Run 是不可分割的连续实验。中途退出后，已持久化的 Trial/request/metric 事实会保留用于审计，
但整个 Run 标记为 `interrupted`，不会进入正式聚合、对比或默认导出；重新压测必须从头创建新的 Run。
如需查看中断事实，可显式执行审计导出：

```bash
uv run perf-benchmark export --db results.db --run-id RUN_ID \
  --include-interrupted --format html --output interrupted-audit.html
```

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
metric = "ttft"
statistic = "p95"
operator = "<="
threshold = "1000ms"
```

Adaptive 要求至少两个严格递增的初始并发、`measured_count_multiplier` 和至少
一条 capacity 条件，不能与 length pair 组合。Adaptive 可以配置统一的 `output_tokens`；
`search_method` 为 `binary` 或 `interpolated`。

所有数据预算在任何 HTTP 请求前完成。`disjoint` 为可能的最差搜索路径预留
warmup 与 measured 区间；`reuse` 的 measured 预算为任一可能 Trial 的最大值。未走到
的预留区间保持未使用，不回收给正式数据。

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
对 Trial 聚合指标判定。每条 Trial criterion 包含 canonical `metric`、`statistic`、`operator`
和带单位或 typed numeric 的 `threshold`。

```toml
[quality]
sweep_guard_logic = "all"
capacity_logic = "all"

[[quality.goodput]]
metric = "ttft_ms"
operator = "<="
threshold = 1000

[[quality.sweep_guard]]
metric = "e2el"
statistic = "p99"
operator = "<="
threshold = "30000ms"
```

Goodput 指标支持 `ttft_ms`、`e2e_ms`、`tpot_ms`、`decode_throughput`。Trial 条件支持
throughput 与 TTFT/E2E/TPOT/decode throughput 的 mean/p50/p90/p95/p99 投影。省略 Quality
时不设质量门槛。

客户端健康门禁可独立配置：

```toml
[quality.client_health]
max_event_loop_lag_ms = 100
max_dispatch_lag_ms = 100
max_cpu_utilization = 0.90
max_rss_utilization = 0.90
max_result_queue_utilization = 0.90
max_fd_utilization = 0.80
max_connector_utilization = 0.95
max_connection_acquisition_wait_ms = 100
max_feed_starvation_ms = 100
```

任一已配置指标不可用或超过阈值时，服务请求成功/失败事实保持不变，但该 Trial 的
`capacity_qualified` 和 `sweep_qualified` 为 false。
