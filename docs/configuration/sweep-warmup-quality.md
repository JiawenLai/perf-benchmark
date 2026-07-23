# Sweep、Warmup 与 Quality

这三个块分别解决不同问题：

- `sweep`：一次 Run 里执行多个 fixed-concurrency trial；
- `warmup`：每个正式 trial 前先发一批不计入 steady 结果的预热请求；
- `quality`：定义单请求 goodput 和整场 trial 的通过条件。

## Sweep

Sweep 当前只支持 `workload.kind = "fixed-concurrency"`。

```toml
[sweep]
concurrencies = [1, 2, 4, 8, 16]
trial_data_policy = "reuse"
units_per_trial = 1000
auto_tune = false
length_pairs = [[512, 128], [2048, 256]]
search_method = "binary"
concurrency_tolerance = 1
threshold_tolerance_pct = 5
```

### 字段

| 字段 | 类型 | 必填/默认值 | 作用和效果 |
|---|---|---|---|
| `concurrencies` | 正整数数组 | 必填、不能为空 | 普通 sweep 中逐个执行的并发值；auto tune 中作为初始搜索种子。值不能重复。 |
| `trial_data_policy` | `reuse`/`disjoint` | 必填 | 每个并发 trial 使用同一批数据，还是使用互不重叠的数据段。 |
| `units_per_trial` | 正整数或正整数数组 | 必填 | 单值表示所有 trial 数量相同；数组必须与 `concurrencies` 等长并按位置对应。 |
| `auto_tune` | 布尔 | `false` | 是否把并发列表用作容量搜索种子，并在通过/失败边界间插入新并发点。 |
| `length_pairs` | `[[正整数, 正整数], ...]` | `[]` | 对每个 `[input_tokens, output_tokens]` 精确长度组合单独建立 selection 并执行 sweep。不能重复。 |
| `search_method` | `binary`/`interpolated` | `binary` | auto tune 在通过和失败并发之间选择下一个测试点的方法。普通 sweep 中不影响计划。 |
| `concurrency_tolerance` | 正整数 | `1` | auto tune 停止搜索的并发间隔；通过点和失败点差值不大于它时不再插点。 |
| `threshold_tolerance_pct` | 0～100 数字 | `5` | sweep guard/capacity 判定的容差。延迟上限放宽该百分比，吞吐下限降低该百分比。 |

### `trial_data_policy`

| 取值 | 数据需求 | 结果含义 |
|---|---|---|
| `reuse` | 至少为各 trial 数量的最大值 | 每个并发从 rank 0 开始；数量不同时形成稳定的嵌套前缀。 |
| `disjoint`（普通 sweep） | 至少为各 trial 数量之和 | 按配置顺序累计分配连续且互不重叠的数据段。 |
| `disjoint`（auto tune） | seed 前缀加搜索最坏路径的数据量 | 实际执行的 Trial 按顺序领取连续且互不重叠的数据段。 |

auto tune 可以使用 `reuse` 或 `disjoint`。`disjoint` 会按搜索方法预留足够数据，使 seed 和动态插入的 Trial 都不重复；未走到的搜索分支不会各自占用固定区间。

### 普通并发 sweep

```toml
[workload]
kind = "fixed-concurrency"
concurrency = 1 # 配置模型要求存在；每个 trial 会被 sweep 值覆盖

[sweep]
concurrencies = [1, 2, 4, 8, 16]
trial_data_policy = "reuse"
units_per_trial = 1000
```

会产生 5 个 trial，每个使用 1000 个 unit。`workload.concurrency` 的值在这些 trial 中会分别替换成 sweep 列表值。

不同并发使用不同且不重复的数据量：

```toml
[sweep]
concurrencies = [1, 2, 4, 8, 16]
trial_data_policy = "disjoint"
units_per_trial = [10, 20, 40, 80, 160]
```

这是一个 Run 内的 5 个 Trial，rank 范围依次为 `[0,10)`、`[10,30)`、`[30,70)`、`[70,150)`、`[150,310)`，selection 至少需要 310 个 unit。

### Length-pair sweep

```toml
[sweep]
concurrencies = [1, 8, 16]
trial_data_policy = "reuse"
units_per_trial = 500
length_pairs = [[512, 128], [2048, 256]]
```

会为每个长度对创建精确过滤：

```text
input_tokens_min = input_tokens_max = pair[0]
output_tokens_min = output_tokens_max = pair[1]
```

示例共执行 `2 个长度对 × 3 个并发 = 6` 个 trial。每个长度对都必须有足够的 unit。length pair 会覆盖该次 selection 的 sampling 长度上下界；其他 selector/orderer 配置保持不变。

`length_pairs` 不会修改 prompt 长度，而是要求 prepared dataset 已经存在精确的 `input_tokens/output_tokens` 组合。任何 Trial 启动前会检查 token 字段覆盖率、每个组合的实际数量、selection/sweep 所需数量，并在失败信息中列出缺少的组合及当前可用组合。

| 数据来源 | 怎样提供长度 |
|---|---|
| `synthetic-token` | manifest 生成并记录实际 input token 和目标 output token；使用离散/常量长度并保证每个组合数量充足。 |
| `openai-messages` | 每条记录提供 `usage.prompt_tokens`；output 优先使用请求 `max_tokens`，否则使用 `usage.completion_tokens`。 |
| `openai-completions` / `time-replay` | 提供 `input_len/output_len`，或 adapter 可读取的 usage/max_tokens 字段。 |
| `mapped-chat` recipe | 配置 `[dataset.tokenizer]` 计算 input tokens，并用 `dataset.fixed_output_tokens` 提供目标 output tokens。 |

源数据没有可靠 token 元数据时，应先补字段、配置 tokenizer/fixed output，或改用可控的 synthetic 数据，而不是直接配置 `length_pairs`。

### 自动容量搜索

```toml
[sweep]
concurrencies = [1, 8, 32, 64]
trial_data_policy = "reuse"
units_per_trial = 1000
auto_tune = true
search_method = "binary"
concurrency_tolerance = 1
threshold_tolerance_pct = 5

[[quality.capacity]]
metric = "ttft_p95"
operator = "<="
threshold = 1000

[[quality.capacity]]
metric = "request_throughput"
operator = ">="
threshold = 20
```

要求：

- 至少两个严格递增的 seed 并发值；
- 必须配置至少一条 `quality.capacity`；
- 不能同时配置 `length_pairs`。

搜索先测试 seed，找到通过/失败边界后继续插入并发点，最终报告最大可接受并发。某一点 `sweep_guard` 失败时，更大的未测 seed 会被剪枝。

当 `units_per_trial` 为数组时，动态插入并发的数据量按相邻 seed 线性插值并四舍五入。例如 `(8, 80)` 与 `(16, 160)` 之间插入并发 10，得到 100 个 unit。

若使用 `disjoint`，每个实际执行的 Trial 按执行顺序领取 selection 中下一段尚未使用的连续区间。以 `1→10、2→20、4→40、8→80、16→160` 为例，capacity 最终为 10 时，一条二分路径可能是 `1、2、4、8、16、12、10、11`，对应区间依次为 `[0,10)`、`[10,30)`、`[30,70)`、`[70,150)`、`[150,310)`、`[310,430)`、`[430,530)`、`[530,640)`；因此并发 10 使用 100 条此前未使用的数据，而不是重新读取前 100 条。

selection 在搜索前冻结，因此还不能预知最终走哪条路径。`binary` 会按“seed 前缀 + 可能二分路径中的最大数据量”校验最低容量；上述配置的最坏路径是 `1、2、4、8、16、12、14、15`，最低需要 720 个 unit，实际 capacity=10 的路径只消费 640 个。`interpolated` 的候选点由指标值决定，容量校验会保守覆盖某一相邻 seed 区间内的所有可能插入点。若改用 `reuse`，并发 10 使用稳定 selection 的前 100 个 unit，只需准备最大值 160 个，但会与其他 Trial 重叠。

使用 `first` 或 `random-without-replacement` 时，配置加载阶段会直接检查 `sampling.count`：上述配置必须满足 `sampling.count >= 720`。使用 `all`、分组配额或经过 token 过滤时，只有建立 selection 后才能知道真实可用量；若少于 720，会在任何 Trial 发请求前拦截，并同时显示最差需求、实际数量以及应调整的 `sampling.count`、`units_per_trial`、`concurrencies` 或 `trial_data_policy`。

`binary` 取上下边界中点；`interpolated` 根据 capacity 指标观测值和阈值估算交点，估算不可用时退回中点。

## Warmup

Warmup 在每个正式 trial 前运行，当前只支持 `dataset.builder = "independent"`。它使用 trial 数据前缀，warmup 完成后正式 trial 仍会从相同起点消费，因此预热不会“吃掉”正式数据。

```toml
[warmup]
ratio = 0.1
concurrency = 4
data_source = "trial-prefix"
```

### 字段

| 字段 | 类型 | 必填/默认值 | 作用和效果 |
|---|---|---|---|
| `requests` | 正整数/null | 与 ratio 二选一 | 每个 trial 预热的请求数；超过 trial unit 数时按实际 trial 数量截断。 |
| `ratio` | `(0, 1]` 数字/null | 与 requests 二选一 | 按 `int(trial_units × ratio)` 计算预热数，最少 1 条。 |
| `concurrency` | 正整数 | 必填 | warmup 使用的固定并发；不继承正式 trial 的并发值。 |
| `data_source` | 固定值 `trial-prefix` | 必填 | 从当前 trial 的数据前缀取 warmup 请求。当前没有其他数据源。 |

固定条数示例：

```toml
[warmup]
requests = 100
concurrency = 8
data_source = "trial-prefix"
```

`requests` 和 `ratio` 必须恰好配置一个。warmup 中任何请求失败会使该 trial 失败；warmup 事件标记为 warmup phase，不进入 steady 阶段的正式吞吐/延迟摘要。

会话 workload 的 `warmup_first_turn` 是另一套机制，见 [会话配置](sessions.md#会话-turn-范围)。

## Quality

省略 `[quality]` 时不设置质量门槛：所有成功请求都计入 goodput，sweep guard/capacity 空条件视为通过。

Quality 有三组条件：

| 组 | 判定对象 | 用途 |
|---|---|---|
| `goodput` | 单个成功请求 | 统计同时满足全部请求级 SLO 的请求数、比例和每秒 goodput |
| `sweep_guard` | 整个 trial 的聚合指标 | 判断该 trial 是否越过安全保护线；auto tune 可据此停止测试更高并发 |
| `capacity` | 整个 trial 的聚合指标 | 定义“可接受容量点”，供 auto tune 寻找最大通过并发 |

### Goodput

TOML 中数组表用双中括号：

```toml
[[quality.goodput]]
metric = "ttft_ms"
operator = "<="
threshold = 1000

[[quality.goodput]]
metric = "tpot_ms"
operator = "<="
threshold = 50
```

每条 criterion 字段：

| 字段 | 取值 | 说明 |
|---|---|---|
| `metric` | `ttft_ms`、`e2e_ms`、`tpot_ms`、`decode_throughput` | 请求级指标 |
| `operator` | `<=`、`>=`、`<`、`>` | 比较运算 |
| `threshold` | 非负数 | 门槛值；时间指标单位为 ms，decode throughput 单位为 tokens/s |

同一个成功请求必须同时满足所有 goodput 条件才算 qualified。goodput 结果包括：

- `qualified`：达标成功请求数；
- `percentage`：达标数 / 成功请求数；
- `rate`：达标数 / trial steady 时长。

同一组内不能重复配置相同 metric。

### Sweep guard 和 capacity

```toml
[quality]
sweep_guard_logic = "all"
capacity_logic = "all"

[[quality.sweep_guard]]
metric = "e2e_p99"
operator = "<="
threshold = 30000

[[quality.capacity]]
metric = "ttft_p95"
operator = "<="
threshold = 1000

[[quality.capacity]]
metric = "output_token_throughput"
operator = ">="
threshold = 500
```

TOML 中应先声明 `[quality]` 的普通字段，再追加 `[[quality.*]]` 数组表，避免重新声明父表。

可用 trial metric：

```text
request_throughput
output_token_throughput

ttft_mean, ttft_p50, ttft_p90, ttft_p95, ttft_p99
e2e_mean,  e2e_p50,  e2e_p90,  e2e_p95,  e2e_p99
tpot_mean, tpot_p50, tpot_p90, tpot_p95, tpot_p99
decode_throughput_mean, decode_throughput_p50,
decode_throughput_p90, decode_throughput_p95, decode_throughput_p99
```

| 字段 | 类型 | 默认值 | 效果 |
|---|---|---|---|
| `sweep_guard_logic` | `all`/`any` | `all` | guard 条件全部通过，还是任意一条通过即算通过。 |
| `capacity_logic` | `all`/`any` | `all` | capacity 条件全部通过，还是任意一条通过即算容量可接受。 |

`threshold_tolerance_pct = 5` 时：

- `<= 1000` 的实际判定阈值变为 `<= 1050`；
- `>= 100` 的实际判定阈值变为 `>= 95`。

容差只在配置 sweep 时应用于 sweep guard 和 capacity，不改变 request-level goodput 门槛。
