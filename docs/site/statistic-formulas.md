# 统计值计算公式

轮次结果按统计时段、指标和统计项划分。先从[指标计算公式](metric-formulas.md)确定样本是什么，再看统计项。例如 `ttft + p90` 先得到这一轮所选时段内的有效逐请求 TTFT，再从这些值中取 P90。

## 标准统计项

记 `x₁, …, xₙ` 为该指标的有效样本，`x(1), …, x(n)` 为从小到大排序后的值。分位数使用 DuckDB 的离散分位函数 `quantile_disc`，从排序样本中取值。下表的排序位置从 1 开始。

| 统计项代码 | 名称 | 计算公式 | 说明 |
| --- | --- | --- | --- |
| `value` | 数值 | `按指标定义直接计算` | 请求数、速率、占用、比例等指标用此统计项。具体分子和分母见指标所在行。 |
| `n` | 样本数 | `count(有效指标样本)` | 单位为 `samples`。ITL 的有效样本是输出事件间隔。 |
| `eligible_n` | 符合统计条件的样本数 | `count(应参与观测的对象)` | 先按指标的选样规则取对象，再判断每个对象有无测量值。 |
| `am` | 算术平均值 | `Σ xᵢ / n` | 每个有效样本权重相同。 |
| `std` | 标准差 | `sqrt(Σ(xᵢ − am)² / (n − 1))` | 使用样本标准差，至少两个有效样本。保留指标的单位。 |
| `tm` | 截尾平均值 | `k = floor(0.1 × n)，mean(x(k+1), …, x(n−k))` | 排序后从两端各去掉 `k` 项。样本不足 10 个时保留所有样本。 |
| `hm` | 调和平均值（HM） | `n / Σ(1 / xᵢ)` | 用于逐请求输入与解码吞吐。全部有效样本必须为正。 |
| `twm` | Token 加权平均值 | `Σ(wᵢ × xᵢ) / Σ wᵢ` | `wᵢ` 是该样本对应的有效 Token 数。适用的三个指标见下节。 |
| `min` | 最小值 | `x(1)` | 有效样本中最小的值。 |
| `max` | 最大值 | `x(n)` | 有效样本中最大的值。 |
| `p1` | P1 分位值 | `x(ceil(0.01 × n))` | 至少 1% 的有效样本不大于此值。 |
| `p5` | P5 分位值 | `x(ceil(0.05 × n))` | 至少 5% 的有效样本不大于此值。 |
| `p10` | P10 分位值 | `x(ceil(0.10 × n))` | 至少 10% 的有效样本不大于此值。 |
| `p50` | P50（中位数） | `x(ceil(0.50 × n))` | 至少一半的有效样本不大于此值。偶数样本取中间偏左的一项。 |
| `p90` | P90 分位值 | `x(ceil(0.90 × n))` | 至少 90% 的有效样本不大于此值。 |
| `p95` | P95 分位值 | `x(ceil(0.95 × n))` | 至少 95% 的有效样本不大于此值。 |
| `p99` | P99 分位值 | `x(ceil(0.99 × n))` | 至少 99% 的有效样本不大于此值。 |

例如有效 TTFT 样本是 `10、20、30、100 ms`。算术平均值是 40 ms，P50 取第 2 项 20 ms，P90 取第 4 项 100 ms。缺少有效样本时相应均值、分位数留空，记录不可用原因。[标准分布实现](../../perf_benchmark/plugins/metrics/standard/distribution_calculations.py)

## Token 加权公式

| 指标代码 | `twm` 公式 | 使用的样本 |
| --- | --- | --- |
| `tpot` | `Σ(L − F 的毫秒数) / Σ(completion_tokens − 1)` | 同时有有效输出跨度和可用输出用量的请求。 |
| `prefill_throughput` | `Σ(逐请求 prefill 吞吐 × prompt_tokens) / Σ prompt_tokens` | 有有效速率且输入 Token 数为正的请求。 |
| `decode_throughput` | `Σ(逐请求 decode 吞吐 × (completion_tokens − 1)) / Σ(completion_tokens − 1)` | 有有效速率且输出权重为正的请求。 |

并发和队列深度的 `value` 使用时长对占用量加权。阶段吞吐的 `value` 使用阶段速率的时间积分。它们各自采用[指标公式](metric-formulas.md)中列出的分母。

## 样本数与缺失值

常见逐请求延迟分布的 `eligible_n` 是该窗口内发送且最终成功的请求数。会话时长、会话请求轮数和会话首轮 TTFT 使用窗口内开始的会话数作为该字段。后续轮 TTFT 的参考数量是 `max(成功请求数 − 窗口内开始的会话数, 0)`。

标准分布记录的有效样本数是参与计算的 `n`，预期样本数采用对应的 `eligible_n`，缺失样本数是 `max(预期样本数 − 有效样本数, 0)`。ITL 的有效值计数按间隔，参考数量取成功请求数，所以 ITL 的有效样本数可以大于预期样本数。Serving Goodput 的比例使用达标数和可判定数，两者也会出现在它的样本字段，计算口径见 [Serving Goodput](metric-formulas.md#serving-goodput)。

如果按输入长度、输出长度或缓存状态分组，每个分组独立计算 TTFT、TPOT、E2E 的 `am`、`p50`、`p95`、`p99`。总样本数统计组内全部请求，符合条件数统计成功请求，有效样本数统计成功且具有该指标测量值的请求。[分组统计实现](../../perf_benchmark/plugins/metrics/standard/groups.py)

## 跨轮重复统计

重复对照先固定负载点、统计时段、指标和统计项，再取每个合格 Trial 的正式值。计算要求成功、有效性校验通过且该指标有值的样本数等于预设重复数。下列后缀附在原统计项后，例如 `p90_median` 表示各轮 P90 的中位数。

| 后缀 | 计算公式 | 说明 |
| --- | --- | --- |
| `median` | `median(各轮值)` | 偶数项取中间两项的均值。 |
| `mean` | `Σ 各轮值 / 轮数` | 各合格重复轮次等权。 |
| `mad` | `median(abs(各轮值 − median))` | 中位绝对偏差，表示跨轮离散程度。 |
| `cv` | `总体标准差 / abs(mean)` | 总体标准差用轮数作分母。均值为 0 时实现记录 0。单位为比例。 |
| `min` | `min(各轮值)` | 合格重复中的最小值。 |
| `max` | `max(各轮值)` | 合格重复中的最大值。 |
| `trimmed_mean_10pct` | `排序后去掉首尾各 floor(0.1 × 轮数) 项并取均值` | 小样本可不裁剪。 |
| `bootstrap_median_ci_lower` | `bootstrap 中位数分布的 2.5% 分位` | 至少两轮。以 Run seed 和该统计身份衍生随机源。 |
| `bootstrap_median_ci_upper` | `bootstrap 中位数分布的 97.5% 分位` | 每次有放回抽取与原轮数相同的样本，共取 2,000 个中位数，分位按 inclusive 插值计算。 |

| 指标代码 | 单位 | 计算公式 | 说明 |
| --- | --- | --- | --- |
| `repetition_expected` | `repetitions` | 数值 · `配置的重复次数` | 同一比较点的预期轮数。 |
| `repetition_valid` | `repetitions` | 数值 · `成功且通过有效性校验的轮数` | 指标自身是否有值另行检查。 |
| `repetition_failed` | `repetitions` | 数值 · `repetition_expected − repetition_valid` | 预期数中未通过或未执行的轮次。 |
| `repetition_qualified` | `boolean` | 数值 · `实际轮数和合格轮数都等于预期时为 1，否则为 0` | 比较点的重复资格。 |

[跨轮计算实现](../../perf_benchmark/plugins/metrics/standard/distributions.py) · [AISBench 与 AgentX 的统计项](metric-profiles.md)
