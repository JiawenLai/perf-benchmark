# 爬坡持续施压与统计窗口

更新：2026-11-02。measurement contract：`standard-window-v14`；SQLite schema：22。完整合法的零输出 Completions 流进入成功人口，TTFT 等缺少输出样本时保持不可用。TTFT、TPOT、ITL、E2E 的传输计时公式与单位不变。Responses 预算终态的成功人口、空成功人口 token 均值不可用语义继续保留。

## 单次爬坡与保持

四个普通 Scheduler 均支持：

```yaml
pipeline:
  scheduler:
    plugin: turn-closed-loop
    settings:
      max_concurrency: 128
      load:
        ramp_up_s: 60
        hold_s: 300
      on_exhausted: cycle
```

并发许可从 1 逐渐增加到 128；前 60 秒是 ramp，之后 300 秒是 hold，360 秒后停止新 offer。实际并发是否达到目标由占用与 validity 证明，不靠自动延长保持时长。

开环配置使用相同 load，另填本模式所需的 request_rate、pending 上限及可选并发上限。request_rate 是终点目标：从零线性增加到目标，然后保持；constant、Poisson、Gamma 均支持。到达率与并发是两类控制量，开环 max_concurrency 只是保护上限。

session-closed-loop 只爬坡活动 Attempt 许可，max_active_sessions 是固定上限。session-open-loop 的 Session/Request 两个独立时钟在相同区间内增长到各自目标，Turn 仍按会话因果串行。

load 与 stop 互斥；ramp_up_s 必须为有限数且 ≥0，hold_s 必须为有限数且 >0。load 必须显式设置 on_exhausted。持续时间使用纳秒时钟可表示的范围，不限制为一天。Trace 回放不接受 load。未配置 load 时，可按数量或总时长运行。

可运行 Mock 配置：[examples/ramp-hold.yaml](../examples/ramp-hold.yaml)。Mock 只验证行为，不代表模型性能。循环输入的缓存语义需单独固定。

## 可靠起点与排空

t0 在资源准备完成、公共调度开始时采集。LoadStartedFact 沿 Metrics → Saver 的可靠队列保存为 Trial 的 load_started measurement；收尾验证它与 offering_started_ns 一致。运行中的计划曲线使用这个起点，不使用 Trial 创建时间。

到期后不再产生新 Session、Turn、retry offer。截止前已经 offered 的 Attempt 继续准备、准入和收尾，可能在 drain 才真正发送 HTTP，必须记录 deferred admission。多轮中尚未执行的 Turn 保持 pending，不持久化为失败。正常定时停止可能留下未完成的 cancelled Session，Run 也可能 cancelled，CLI 退出码为 1；工具执行状态、请求事实和负载资格分别保存。判断计划是否完成时检查 `execution_status`、`load_completed` 与 hold availability，不能只看 Run 状态。

取消、writer 故障和 pending 过载仍保留已提交部分结果。爬坡 timer 每 Trial 一个，收尾必定撤销。没有 load 时不创建这个 timer。

## 全程、保持、占用三类窗口

| 窗口 | 定义 |
| --- | --- |
| overall | 完整请求事实时间范围 |
| hold | [t0 + ramp, t0 + ramp + hold)，计划保持的精确边界 |
| steady_occupancy | 实际 in-flight ≥ ceil(metrics.steady.min_ratio × 目标并发) 的最长连续段 |
| last30s | 全程最后最多 30 秒 |
| drop_first_20pct | 从全程时间轴去掉前 20% |
| steady_strip_10pct | 从占用稳定段去掉首尾各 10% |

metrics.steady 默认 min_ratio=0.95、min_duration_s=1；只影响占用窗口。达到占用阈值不证明吞吐、队列或尾延迟已稳定。开环没有目标并发，occupancy 窗口可以 unavailable，hold 仍可以正常计算。

hold 未配置、尚未开始、提前中止分别记 load_not_configured、hold_not_started、hold_incomplete。诊断保留 hold_observed_duration_s。长时间排空不能把提前停止的 load 变成完整 hold；drain 中失败也不抹去已观测的窗口。

## 跨窗口归属与新增指标

请求延迟分布继续按 request_ns 选择最终 Turn，允许在 drain 才完成；原有成功/availability 资格不变。完成吞吐使用窗口内 response_completed_ns，不能把窗口后完成的请求倒灌进窗口吞吐。Token 使用服务端 usage 的既有完成归属，缺失仍未知。

新增指标：

- offered_rps：窗口内最终 Turn 的 offer 数 / 窗口秒数。
- admitted_rps：窗口内最终 Turn 的准入数 / 窗口秒数。
- completed_rps：窗口内最终 Turn 中已观测到 `response_completed_ns` 的响应完成数 / 窗口秒数，成功、失败、取消均可计入；workload_rps 仍只用成功响应完成。缺少响应完成时间的领域终态不计入此速率，也不拿 Turn 清理完成时间替代；因此该指标不等于所有领域终态的完成速率。
- pre_output_concurrency、output_concurrency：已提交最终 Turn 的客户端可观测首输出前、首输出后区间的时间加权在途数。包含排队、网络；不是 GPU prefill/decode 并发。非流式、缺时钟或部分覆盖保留不可用原因。

请求重试继续独立记录为 Attempt，新流量指标按最终 Turn 统计，不等于所有 Attempt 的发送率。window_cohorts 单列 carry_in_completions、carry_out_completions、deferred_admissions；最后一项按 Attempt offer/admission 统计。

10 秒 timeline 桶可回填，运行中只有已提交结果，不能当作已经收齐的精确 hold。总体 P99 从原始样本计算，不平均分桶 P99。

Workbench 在压测现场、测试结果与完整结果的图表总览中统一展示“负载与响应”：默认保留最近采样的实测负载、输出吞吐和一张目标/实测趋势图。并发模式比较 requests，请求到达率模式比较 req/s，Session 到达率模式比较 sessions/s；不同单位不叠在同一轴上。实线保留完整统计桶区间与缺口，虚线表示有界采样的名义配置计划，不代表实际施压或达标事实。没有爬坡时显示恒定目标和实际负载；“请求阶段明细”默认折叠，展开查看请求进入、首输出前、输出中、响应完成。

运行中按真实时间跟随服务端数据，没有播放、倍速或进度条。当前计划并发/到达率根据可靠调度起点和服务端观测时刻计算，约每 5 秒随页面刷新；实测过程显示各轮次最近完整的 10 秒桶，并标注采样起点。二者不保证同时，桶均值不是瞬时并发。结束后直接展示完整曲线，最新采样数值明确区别于全程汇总，既不循环回放，也不按浏览器时间制造新数据。更新数值和完成曲线使用短暂淡入，减少动态效果偏好下关闭；页面暂停冻结当前计划和实测快照，离屏与后台标签页停止本面板读取。

“负载曲线与保持统计”按需展开，查看目标/实测完整曲线、保持窗口对照与跨界证据，折叠时不加载这些明细。名义目标线保留完整配置，终态的当前计划数值以保存的停止发压时刻为上限，提前结束不会补画为完成保持。缺少可靠起点、停止事实、完整桶或阶段测量时保留未知及原因；计划进度和动画不代替负载资格、精确 hold 统计或请求事实。

## SLO 与容量搜索

配置 load 时，容量 search 的 SLO 省略 window 会在解析期规范化为 hold，显式选择其他窗口会被拒绝。Metrics Plugin 必须声明 hold 能力；缺失时启动前失败。GuideLLM 各步复用同一 load，插值基线从预先选择的正式 hold/workload_rps 读取；缺失不回退到 overall。

hold 内按终点并发/速率核对压力、时长、样本数、lag、admission 和交付覆盖。此前有 ramp 不会让完整 hold 自动无效。Poisson/Gamma 的目标数量是期望，实际数量受随机性影响；按预先配置的容差判定，不把随机差额称为已证明的丢请求。

压力不足、数据不足、工具故障或 hold 不完整时为 indeterminate，不能形成服务容量失败上界。正式 SLO 与负载 validity 是两个条件。

## 报告与诊断

Console、离线 HTML 和 Workbench 展示 overall 与 hold；占用窗口继续独立保留。Workbench 显示计划阶段、已观测保持、drain、目标/已提交实际曲线与跨界证据。窗口不可用不填零。关闭 Observation 仍保存正式结果；缺少时钟锚点时不伪造墙钟对齐。

Effective/Active 吞吐仍分别采用全窗口分母与该阶段活动时间分母，与 overall/hold/steady_occupancy 的选窗区别独立。SSE event 不等于 token，客户端首输出边界不等于服务端 GPU 内部阶段。

详见 [实施计划](ramp-hold-implementation-plan-2026-10-22.md)、[调研](research/ramp-hold-load-models-2026-10-22.md)。
