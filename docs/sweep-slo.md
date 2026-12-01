# Sweep 与多指标 SLO 搜索

四个 turn / session、open-loop / closed-loop Scheduler 均支持 `settings.sweep`。
普通运行保持标量参数；扫描轴不能同时在 settings 中重复声明。旧 `max_concurrency: [1, 2]`
已删除，改用 `sweep: {axis: max_concurrency, values: [1, 2]}`。
`sweep.kind: guidellm` 是另一条多阶段序列（同步、吞吐、再插值 constant 或 Poisson），不走 axis/search。
各步共享 Scheduler.settings.load；有 load 时基线从正式 hold 吞吐读取，无 load 时使用预先选定的 overall。缺少所需窗口/指标会失败，不发生窗口回退。

```yaml
pipeline:
  scheduler:
    plugin: session-closed-loop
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
        validity: {min_duration_s: 10, max_scheduler_lag_ms: 20, load_tolerance_ratio: 0.1}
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

`goodput_rate` 对应 vLLM bench serve 的 request goodput：达标请求数除以时长。vLLM 只统计成功
请求，`output_tokens <= 1` 时把该请求的 TPOT 当作 0 再参加 SLO；失败请求不进入分子。本项目的
必需指标缺失或 TPOT 不可观测则该请求不合格，且 `goodput_percentage` 的分母保留失败和取消。
SLO 名称 `e2el` 对应该处的 `e2e`，结束点仍是本项目的协议完成时钟。完整对照见
[服务压测指标对照](serving-benchmark-metrics.md)。

`perf-benchmark run --goodput ttft:<ms> tpot:<ms> e2el:<ms>` 另写 `request_goodput`、`output_token_goodput`、联合 `slo_attainment`，以及每个已列目标的达标比例和 conforming / determined 计数（`serving-goodput-v2`，[GuideLLM #1270](https://github.com/vllm-project/guidellm/issues/1270)，tip `6ca1b874b4bbf6c4f446bbc8f15d4a94bca7fda2`）。失败计入未达标；取消和不完整排除；成功请求缺少某个目标的测量时只退出该目标和联合分母，不记失败。`output_token_goodput` 只累加同时满足全部已列目标的成功请求的服务端 completion token，分母与 `request_goodput` 相同。可判定人口的达标 token 为 0 时记 `0.0`；没有可判定人口、窗口时长不是正数，或任一达标成功请求缺少 usage 时为 unavailable，不用事件数代替。`output_len <= 1` 只在这条 TPOT 检查里取 0。它不改这里的 `goodput_rate` / `goodput_percentage`，也不改 TTFT / ITL / TPOT / E2E 公式。未传 flag 时这些指标不出现。人口、零与不可用的差别见 [服务压测指标对照](serving-benchmark-metrics.md)。

## 窗口与判定

不配置 load 时 `window` 默认 `overall`。load 容量 search 省略时在解析期规范化为 hold，显式其他窗口被拒绝；运行期不回退。
延迟/成功率沿用 request-start cohort，token 吞吐沿用成功 response-completion cohort，
Session 指标沿用各自既有 cohort。overall 的边界遵循正式测量窗口，不包含准备或数据库耗时。

所有规则采用 AND、包含等号，保存每条规则证据。全部有效且达标为 pass；任意明确违反为 fail；
没有失败但缺少必要证据为 indeterminate。分布统计 `min_samples` 默认 1，按有效样本检查；
标量检查既有 availability 和分母有效性。无法观测的指标不填零，不自动剔除规则。
每点执行 repetitions（默认 3）次；全部通过该点才通过，不平均 P99、不挑最好一次。

## 搜索轴与有限性

| Scheduler | 可扫描的负载轴 |
| --- | --- |
| turn-closed-loop | max_concurrency |
| session-closed-loop | max_concurrency、max_active_sessions |
| turn-open-loop | request_rate、max_concurrency |
| session-open-loop | session_rate、request_rate、max_concurrency、max_active_sessions |

负载轴之外，四个 Scheduler 还可以把 `nextn`、`acceptance_rate` 或
`speculative_acceptance_proxy` 当作扫描维度。它们可以是 `sweep` 上的固定字段，也可以本身作为
`axis` 配合 `values`。作为 axis 时，并发和速率保持 settings 里的固定值，不注入到请求参数。
`nextn` 是正整数；两个接受率字段是 (0, 1] 的有限数，一次只能声明一个。
`speculative_acceptance_proxy` 在这里只是声明的扫描维度名称，不改写客户端用输出事件估算的同名指标，
也不是服务端 draft 接受率。这些维度写入 Trial metadata 的 `sweep_dimensions` 和 sweep definition。
客户端不把它们乘进吞吐，不改 TTFT、ITL、TPOT。服务端 MTP / spec-decode 计数是后续工作。

一次只改一个轴，其余参数固定。session 闭环全范围必须满足活跃 Session 上限不小于请求并发。
速率轴可用小数，max_* 轴使用正整数。values 与 search 互斥；固定点模式执行全部点，普通 SLO
失败不提前退出。search 必须有 SLO，并显式填写示例中的全部边界、精度和预算字段。

显式并发或请求速率扫描可以给 `stop.session_count` 填整数列表。条数与档位按相同顺序一一对应。例如
`sweep: {axis: request_rate, values: [2.5, 1]}` 配上 `stop: {session_count: [100, 40]}`，
先以每秒 2.5 个请求调度 100 段会话，再以每秒 1 个请求调度 40 段。每个 Trial 从所选数据集开头重放。
两档都要跑相同会话时可填相同条数。多轮场景的固定 `session_rate` 控制每秒进入的新会话数，一段会话可产生多个请求。
Poisson 到达复用 Run 的 `seed`，相同配置和种子可重放相对目标到达时间。实际发出时间和模型响应时间仍随运行变化。

多轮闭环的显式并发扫描中，`max_active_sessions` 可以填一个共同上限，或填与档位数相同的正整数列表。
例如并发 `[4, 1]` 配活跃会话上限 `[5, 2]`，第一档允许 5 段会话同时进行、最多 4 个请求同时发出。每档会话上限至少为同档请求并发。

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

## 峰值吞吐点与 SLO 达标点

Console 与 HTML 把这两个点分成两行，完成 rps 与到达 rps 也分成两列。它们不是同一个数。

| 字段 | 含义 |
| --- | --- |
| 峰值吞吐点 | 本次扫描里负载有效点的最大**完成 rps**。完成 rps 是已保存的 `workload_rps`：成功完成数 / 测量窗口，对应 GuideLLM 报告里的 Req。SLO 失败但负载仍有效的点可以成为峰值。 |
| SLO 达标点 | 仍通过本次 `sweep.slo` 规则的最高负载点。规则可以是 TTFT、ITL、TPOT、E2E、成功率，或 `goodput_percentage` 这类目标达标比例。达标判断沿用搜索已经写入的 pass/fail，不在报告里重算延迟公式。 |

到达 rps 是配置的请求速率。恒定开环写成 `constant@x`，Poisson/Gamma 写成对应分布名加 `@` 速率。它不是完成速率。闭环并发搜索（场景 09–11 的 `max_concurrency`）没有到达目标，到达列记为不适用，完成 rps 仍单独给出。扫描轴是 `request_rate` 时，轴上的 `x` 就是到达速率；该点的完成 rps 可以更低，因为服务跟不上时完成数不等于 `constant@x`。

同一点的重复实验取完成 rps 的最小值，不挑最好一次。负载无效、执行未完成或重复之间 pass/fail 不一致的点不建立峰值或达标点。`boundary_confirmed` 与 `upper_limit_passed` 的达标点标为已复测；固定点扫描的最高通过值标为已测最高通过点，不外推未测档位。预算耗尽、不稳定或取消时，若较低点曾经通过，只标为未经确认的观测通过点。

这与 GuideLLM 把无约束峰值和 SLO 约束下仍可达的速率分成两列的读法一致，但有意保留这些差距：本扫描不另跑 synchronous/throughput profile，峰值只来自已经测到的负载有效点，短窗口、ramp 或停在 SLO 边界都会低估饱和峰值；达标用的是聚合 SLO 与可选 goodput 比例，不是 GuideLLM goodput profile 的逐请求 attainment 置信区间；ITL 仍是输出事件间隔，TPOT 公式不变。参考数量级（TTFT 200 ms 与 ITL 25 ms 时达标约 3.5 rps、峰值约 13 rps）只说明两列可以差一个数量级，不是本仓库的标定结果。

## 负载有效性与不确定边界

Sweep 的每条 Trial 记录保存独立的 `TrialValidity`：执行终态、负载有效性及原因、质量状态。
SLO checks 保留各自的规则、观测值和失败原因。任意有效性不足会将该点的容量判定置为
`indeterminate`，包括部分执行、未完成的准入请求、未提供足够规则证据，以及配置的有效性
条件不满足。即便另一条 SLO 明确超标，该点也不更新失败边界。

可配置的有效性条件：

```yaml
sweep:
  axis: request_rate
  values: [10, 20, 40]
  validity:
    max_scheduler_lag_ms: 20
    min_duration_s: 30
    load_tolerance_ratio: 0.1
  slo:
    window: overall
    min_samples: 1000
    rules:
      - {metric: ttft, statistic: p99, op: le, value: 1s}
```

`max_scheduler_lag_ms` 是每个已声明到达时钟的最大允许滞后，单位毫秒。
Request 资格观察值 `scheduler_lag_max` 仍按 `offered_ns` 落入资格区间的 Attempts
计算最大 `(offered_ns - target_ns)`。正式 Request 指标 `scheduler_lag_max.value`
仍按 `admitted_ns` 落入正式窗口取样，正式 `scheduler_lag` 仍为均值；这两个取样口径不合并。
Session 声明 `target_session_rate` 时，另保存资格观察值 `session_scheduler_lag_max`，
按 `offered_ns` 落入 Session 施压资格区间的 Sessions 计算同一时间差。区间为
`[max(offering_started_ns, window.start_ns), min(session_offering_finished_ns, request_offering_finished_ns, window.end_ns))`，
沿用已有 Session 压力窗口，包含左边界、排除右边界与 drain，不检查落在区间外的计划到达。
`admitted_ns - offered_ns` 是准入等待，不计入时钟滞后。
两种时钟分别与同一个阈值比较，等于阈值仍有效；Session 超标原因是
`session_scheduler_lag_ms_violated`。声明 Session 时钟但缺少区间、样本或样本的 target 时间戳时，
观察值为 null，原因为 `session_scheduler_lag_unavailable`，不填零或借用 Request 证据。
未声明 Session 时钟时不增加此校验；未请求负载资格的普通运行仍为 not_applicable。

`min_duration_s` 比较发压区间与所选正式窗口交集的持续时间，保存在有效性观察值
`request_offering_duration` 中，不包含 drain。条件所需窗口、指标或
单位不匹配时为不确定，不回退到其他窗口。存在时钟落后但未配置容忍度时，也不能确认容量。
闭环目标压力覆盖已由同一 Metrics 有效性判断中的时间加权在途数或活跃 Session 检查；
客户端 CPU/RSS 充足仍须结合独立客户端能力验证，不能只凭压力比率推断。

Console/HTML 展示每个重复及边界复测的有效性和 SLO 证据。质量目前为 `unverified`，
不表示通过质量评测。单次 Trial 不产生重复置信结论。已有重复统计只使用执行成功且
指标可用的 Trial；`repetition_qualified` 另要求预定重复数完整且每轮通过负载资格。

默认每个 sweep 点预先声明三次重复，`max_trials` 包括边界复测。普通非 sweep 运行的
默认仍为一次。一般本地文件会计算来源内容摘要，Hub 来源只有固定 commit revision 才标为
已核实；其他来源在比较中保持未知。Trace 准备包另有输入文件 SHA-256 manifest。


## 负载证据与重复资格

有效性由 Metrics 基于冻结的 ValidityRequirements、TrialSchedulingFact 和同一批请求事实计算，
结果同时写入 Trial SQLite 并返回 Scheduler；不在 Scheduler 或展示层重算。`min_duration_s`、
`max_scheduler_lag_ms`、`load_tolerance_ratio` 缺少任一项时容量结论为 indeterminate；其中
`turn-open-loop` 与 `session-open-loop` 的 `request_rate` 自适应搜索在启动时直接拒绝缺少任一项的配置，错误列出
缺失字段，不隐式填充阈值。固定速率及 `values` 扫描仍保留原有行为。测量窗口与
min_samples 沿用 sweep.slo.window/min_samples；普通运行可以在 Scheduler.settings.validity 中
直接配置 window/min_samples 及上述三项，不配置则负载资格 not_applicable。

压力分母使用实际发压起止与所选正式窗口的交集，排除准备与 drain。开环比较目标到达数、实际 offered
及同窗 admitted；不能只因请求最终排空就忽略客户端阻塞。闭环使用实测时间加权在途数或活跃 Session，
不把配置上限当成实际压力。constant/Poisson/Gamma 的间隔不事后归一化，随机波动由显式容忍度判断。
线性 ramp 可以做固定点实验，但不能用于单一稳态容量搜索。

SLO 标量也要求对应正式分母，未知或不足时为 indeterminate；`value` 不豁免样本检查。只有负载有效且
SLO 全部可判定时才更新容量边界。有效负载下 SLO 失败形成失败边界；执行故障、客户端限制、窗口或
样本不足均不成为服务容量失败点。历史探测与边界复测使用不同 repetition group，保留矛盾证据。

重复汇总纳入执行成功、负载有效、对应指标可用的 Trial，**保留有效但 SLO 失败的结果**。不足预先
冻结的重复次数时区间不可用，显示有效/预定/缺失计数及 Trial 原因。单次运行不生成重复置信区间；
bootstrap 中位数区间只是重复 Trial 汇总值的不确定性，不能解释为请求 P99 或 SLO 超标概率的保证。

## 单轮 RPS 搜索

完整配置见 [openqa-rps-slo.yaml](../examples/openqa-rps-slo.yaml)。使用 `turn-open-loop`，
设置 `sweep.axis: request_rate` 和 `sweep.search`，不要同时设置固定 `request_rate`。
速率单位是 req/s，支持小数；示例采用 constant 到达、每 Trial 按时间停止、循环数据集和三次重复。
数据路径、模型、速率范围和 SLO 阈值需要按实际负载修改。真实服务验收沿用
`PERF_BENCHMARK_REAL_E2E=1` 与 `PERF_BENCHMARK_SERVING_E2E_CONFIG` 显式指定部署配置。

目标 RPS 是到达计划；实际 offered/admitted 压力由 Metrics 在发压区间与正式窗口的交集内
计算，结果中的 `request_load_ratio`、`request_admitted_ratio` 保留与目标的比率。
完成吞吐 `workload_rps` 使用自身正式测量窗口，包含响应完成过程，不能替代施压有效性。
例如并发上限阻塞准入，即使最终全部排空、延迟 SLO 已超标，施压不足的点也只是
`indeterminate`，不形成服务容量失败上界。调度延迟、样本不足和工具故障同样不能建立边界。

`boundary_confirmed` 表示在给定 resolution 内复测确认了通过/失败区间；
`upper_limit_passed` 只表示配置的搜索上限通过复测。预算耗尽、非单调或证据不足时保留原状态，
已有通过点只能称为观测通过点，不能称为已确认容量，更不能外推服务的绝对最大 RPS。

## 多轮 request-rate 搜索

使用 `session-open-loop`，固定 `session_rate`，只扫描 `request_rate`。Session 到达与 Request
到达使用独立时钟；同一 Session 内的 Turn 严格串行。`request_rate` 控制全部 Attempt，重试
同样占用速率预算，不等同于新 Turn 数。以下 settings 可配合
[ShareGPT 多轮示例](../examples/sharegpt-recorded-openai.yaml) 的其他 Stage 使用；速率与阈值仅用于说明配置：

```yaml
plugin: session-open-loop
settings:
  session_rate: 5
  arrival_distribution: constant
  max_pending_sessions: 256
  max_pending_requests: 256
  sweep:
    axis: request_rate
    search: {min: 8, max: 12, initial: 10, resolution: 0.5, max_trials: 60, timeout_s: 3600}
    validity: {min_duration_s: 20, max_scheduler_lag_ms: 20, load_tolerance_ratio: 0.1}
    slo:
      window: overall
      min_samples: 100
      rules:
        - {metric: e2e, statistic: p99, op: le, value: 5s}
        - {metric: success_rate, statistic: value, op: ge, value: 0.99}
  repetitions: 3
  stop: {duration_s: 30}
  on_exhausted: cycle
```

Metrics 分别验证 Session、Request 的 offered 和 admitted 压力。会话进入正常但后续轮供给不足，
或请求速率正常但会话准入被 `max_active_sessions` 限制，均为 `indeterminate`；即使另有 SLO 超标，
也不建立服务失败上界。`max_concurrency` 也是上限，不自动提高它或会话率来补足目标压力。
`max_scheduler_lag_ms` 同时检查 Request 与 Session 各自到达时钟的最大滞后。
Session 延迟后补发即使恢复总施压量，仍可能因到达节奏不合格而使搜索结论为 indeterminate；
它不改写请求或执行状态，不建立服务失败上界，也不能参与重复资格的有效样本。

在无重试、会话完整执行的长期稳态下，`2 sessions/s × 3 turns` 约提供 `6 requests/s` 的请求需求；
把 Request 目标设为 8，不保证真的施加了 8 RPS。该估算不是启动硬约束：实际轮数、失败中止、重试和
有限窗口都会改变供给。判断使用持久化的两类实际压力，不根据平均轮数拒绝配置或自动换算速率。

结果只对固定会话率、输入会话和资源限制成立。降低 Request 速率可能增加会话等待，导致
`session_duration` 等指标变差；不能普遍假设低速率更容易满足会话 SLO。应先用 `values` 检查这类
负载的单调性；搜索保留已观测到的非单调或复测矛盾，不保证发现所有未探测区域的非单调行为。
Turn 的 `success_rate`、E2E 与 Session 的 `session_success_rate`、`session_duration` 使用各自分母，
大量 Turn 不能补足 Session SLO 的样本数。按时间停止时未执行后续轮仍为 pending，不伪造失败请求；
请求 SLO 通过也不表示所有会话完整完成，应同时查看 Session 完整性指标。

Trial 的整体 status 继续保留请求/Session 失败影响；新增 execution_status 独立表示工具执行是否完成。
请求返回服务端错误不等于工具故障，因此在负载有效、SLO 分母充分时，success_rate 等 SLO 仍可明确失败。
协议契约错误、客户端工具错误另列有效性不足。正式测试应显式配置成功率 SLO，不能把延迟 SLO 理解为
隐含的成功率要求。质量关联单独存于 Run evidence 与 Trial 准备事实，不混入负载有效性公式。

## 固定档位 Pareto

`sweep.values` 按给定顺序跑完每个档位。单个档位 SLO 失败或执行失败记为 fail / indeterminate，
不中止其余档位，搜索终态仍是 `completed`。可运行示例是
[examples/scenarios/12-sweep-values-pareto.yaml](../examples/scenarios/12-sweep-values-pareto.yaml)：
并发 1、2、4，固定 `nextn: 1` 与 `acceptance_rate: 1`。同一文件里的注释说明如何把 `nextn` 或
接受率改成扫描轴。场景 01–03 是更长的并发 `values` 扫描。

HTML Exporter 在报告的 `#pareto` 画这张图。示例把报告写到
`examples/scenarios/debug/12-sweep-values-pareto.html`（相对该 YAML 所在目录的 `output`）。
未单独指定时，HTML Exporter 的默认文件是 `report.html`；`perf-benchmark run --output-database`
会把 HTML 输出改成该数据库路径加 `.html`。

| 轴 | 指标 | 单位 |
| --- | --- | --- |
| 横轴，每用户 tok/s | `decode_throughput` 的 `am` | tok/s |
| 纵轴，总吞吐 | `workload_completion` 的 `value` | tok/s |

纵轴不用 `effective_decode_throughput`。`workload_completion` 是窗口内完成 token 数除以测量窗口时长，
窗口取 `sweep.slo.window`，缺省 `overall`。实线只连接负载有效且 SLO 通过、并且两项都可用的点。
重复实验取 `workload_completion` 最小的那一次，横轴用同一次 Trial 的 `decode_throughput.am`。
失败或 indeterminate 若仍有这两项指标则画成虚点，否则省略。没有通过点时保留表格、不出折线。
一点失败不取消整张图。

## 每 GPU 吞吐

`application.conditions.gpu_count` 是可选正整数。`perf-benchmark run` 和
`examples/scenarios/run.py` 把它复制到 `pipeline.metrics.settings.gpu_count`。
也可以只写 metrics 字段。两者同时出现时必须相同。

配置之后，标准指标目录增加可用的 `workload_completion_per_gpu`（tok/s），等于
`workload_completion / gpu_count`。分母只使用这个配置整数，不读取 `CUDA_VISIBLE_DEVICES`。
未配置时该指标保持 unavailable，原因 `gpu_count_not_configured`，Run 不因此失败。
HTML Pareto 表在至少有一个数值时增加这一列。

## 跨 Run 合并（未实现）

本卡不把多次 Run 的点画到同一张 Pareto 上，也不因此阻止合并代码。若以后增加一致性检查，
固定字段至少包括模型、`gpu_count`、数据集、tokenizer、`nextn` 和声明的接受率；不一致只应 WARN，
不改本次单 Run 图。
