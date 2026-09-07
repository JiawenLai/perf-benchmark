# Sweep 与多指标 SLO 搜索

四个 single-turn / multi-turn、open-loop / closed-loop Scheduler 均支持 `settings.sweep`。
普通运行保持标量参数；扫描轴不能同时在 settings 中重复声明。旧 `max_concurrency: [1, 2]`
已删除，改用 `sweep: {axis: max_concurrency, values: [1, 2]}`。

```yaml
pipeline:
  scheduler:
    plugin: multi-turn-closed-loop
    settings:
      max_active_sessions: 256
      stop: {duration_s: 60}
      on_exhausted: cycle
      repetitions: 3
      sweep:
        axis: max_concurrency
        search:
          min: 1
          max: 256
          initial: 8
          resolution: 1
          max_trials: 60
          timeout_s: 3600
        slo:
          min_samples: 1000
          rules:
            - {metric: ttft, statistic: am, op: le, value: 1s}
            - {metric: tpot, statistic: am, op: le, value: 50ms}
            - {metric: e2e, statistic: p99, op: le, value: 1m}
            - {metric: success_rate, statistic: value, op: ge, value: 0.99}
```

## 阈值、单位与统计

`value` 支持非负裸数值或严格的带单位字符串。时间后缀为 `ns/us/ms/s/m/h`（m 为分钟），
例如 `0.5s`、`1.5m`、`1h`；token、请求和会话速率分别为 `1000tok/s`、`100req/s`、
`10sessions/s`。不支持独立 `unit`、百分号、复合表达式、未知后缀或非有限值。
裸数值使用该指标正式单位；比例使用 0–1 口径的数值。

| 指标 | 正式单位/裸数值单位 |
| --- | --- |
| TTFT、E2E、Session 首轮与后续轮 TTFT | s |
| TPOT、ITL、其他时延 | ms |
| token 吞吐 | tok/s |
| 请求/会话速率 | req/s、sessions/s |
| 比例、数量、并发 | ratio、对应计数单位 |

TPOT 的 ms 表示每输出 token 间隔的平均毫秒数，分母仍是既有有效 decode token 数。
`1s` 和 `1000ms` 的阈值等价；`tpot <= 1s` 规范化为 `1000ms`。
原始 `*_ns` 时间戳不改变；正式指标在 Metrics 边界统一换算。数量统计 `n/eligible_n` 不缩放，
重复统计 CV 无量纲，不重复换算。

统计必须由所选 Metrics Plugin 的 `describe()` 正式提供：TTFT/E2E 可用 am、百分位等；
TPOT 支持 am/twm/百分位，**不支持 hm**。am 对有效请求等权，twm 沿用既有 token 权重；
TPOT P99 是请求级 TPOT 分布的 P99，不是逐 token 间隔的 P99。ITL 仍为 output-event interval。
多个延迟 P99 同时达标不能解释为 99% 请求同时达标；需要这种联合判定时使用下文的
逐请求 goodput 规则。

## Goodput 设置

Goodput 的“单个请求是否合格”由 Standard Metrics Plugin 设置，不从 Scheduler 的
`sweep.slo` 反向推导：

```yaml
pipeline:
  metrics:
    plugin: standard
    settings:
      goodput:
        rules:
          - {metric: ttft, op: le, value: 1s}
          - {metric: tpot, op: le, value: 50ms}
          - {metric: e2e, op: le, value: 10s}
```

当前支持 `ttft`、`tpot` 和 `e2e`，每条规则使用 `le` 或 `ge`，阈值的单位规则与
`sweep.slo` 相同。只有请求终态为 succeeded，且所有必需指标都可观测并通过 AND
判定时，该请求才计入 goodput。缺失必需指标的请求不合格，但会在窗口 diagnostics 中单独计数。

Goodput 按 request-start cohort 聚合，与延迟和成功率使用同一窗口分母：

- `goodput_qualified` = 联合规则合格的请求数；
- `goodput_rate` = `goodput_qualified / window_duration_s`；
- `goodput_percentage` = `goodput_qualified / admitted`，其中 admitted 为窗口内已开始的请求，
  失败、取消或超过阈值的请求都留在分母中。

未配置 `metrics.settings.goodput` 时，三个指标保留在目录中，但以
`slo_not_configured` 标记为 unavailable。自适应搜索如需要以 goodput 为边界，再在
`scheduler.settings.sweep.slo.rules` 中对 `goodput_rate` 或 `goodput_percentage` 设置 Trial 级目标。

## 窗口与判定

`window` 默认 `overall`，可显式选择 Metrics 提供的其他窗口；不存在自动窗口回退。
延迟/成功率沿用 request-start cohort，token 吞吐沿用成功 response-completion cohort，
Session 指标沿用各自既有 cohort。overall 的边界遵循正式测量窗口，不包含准备或数据库耗时。

所有规则采用 AND、包含等号，保存每条规则证据。全部有效且达标为 pass；任意明确违反为 fail；
没有失败但缺少必要证据为 indeterminate。分布统计 `min_samples` 默认 1，按有效样本检查；
标量检查既有 availability 和分母有效性。无法观测的指标不填零，不自动剔除规则。
每点执行 repetitions（默认 1）次；全部通过该点才通过，不平均 P99、不挑最好一次。

## 搜索轴与有限性

| Scheduler | 可扫描的轴 |
| --- | --- |
| single-turn-closed-loop | max_concurrency |
| multi-turn-closed-loop | max_concurrency、max_active_sessions |
| single-turn-open-loop | request_rate、max_concurrency |
| multi-turn-open-loop | session_rate、request_rate、max_concurrency、max_active_sessions |

一次只改一个轴，其余参数固定。multi-turn 闭环全范围必须满足活跃 Session 上限不小于请求并发。
速率轴可用小数，max_* 轴使用正整数。values 与 search 互斥；固定点模式执行全部点，普通 SLO
失败不提前退出。search 必须有 SLO，并显式填写示例中的全部边界、精度和预算字段。

自适应搜索假设低扫描值通过、高扫描值失败。开环并发上限可能缓解排队，吞吐下限可能在高值才
通过，多轮双资源限制也可能导致非单调；此算法不保证发现这些情况下的全部可行区间，固定点
扫描不依赖单调假设。不要将配置并发上限解释为实测活跃并发或最大 TPS。

先倍增/减半建立 L（已测通过）、H（已测失败），再对跨阈值的规则插值，选最早预测违反的位置。
重复样本使用对该约束最不利的值预测。候选限制在区间中间 50%，无有效交点取中点；整数候选
必须严格位于内部。最终判断来自实测，多指标切换不重置区间或预算。

| 终态 | 含义 |
| --- | --- |
| boundary_confirmed | H−L 达到精度，两端各一组复测一致 |
| upper_limit_passed | 上限复测通过，只确认达到配置上限 |
| no_feasible_point | 下限复测失败；在单调假设下未找到可行点 |
| budget_exhausted | 次数不足以运行完整组或总时间耗尽 |
| indeterminate | 必要指标、窗口或样本不可用 |
| unstable | 复测翻转或发现单调性矛盾，不无限复测 |
| cancelled | 用户取消，保留已提交数据 |
| failed | 工具故障，继续使 Run 失败 |
| completed | 固定点扫描完成；各点 SLO 仍可失败 |

每个启动的 Trial 都计入 max_trials，包括重复、复测和未完成 Trial。确认前预留整组预算。
总超时取消当前执行，再完成可靠清理；清理耗时可超出搜索预算。超时 Trial 保留取消事实，
Run 沿用已有取消终态，搜索终态记录 budget_exhausted/timeout。普通服务请求失败与工具故障
分开，不能将 writer、Metrics 或执行进程故障当成服务容量边界。

报告读取 SQLite 中的窗口、原始/规范化阈值、实测值、Trial IDs、通过/失败边界和停止原因。
未复测确认的最佳已测点不能称为精确容量；精度大于 1 时必须结合剩余区间解释结果。
