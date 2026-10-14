# Trace 请求时间线验证（2026-09-09）

## 实现与口径

一个 request 一条泳道。橙色表示客户端等待首输出，后续绿色每一段表示相邻输出事件间隔；
这些区间连续组成客户端输出接收区间，不另外绘制一条阶段泳道。悬浮显示本段原始
时间差、Attempt 和来自 Metrics 的 TPOT。TPOT 不用 mean(chunk ITL) 替换：只有每个 chunk
恰好对应一个 token 时，两者才相等。

Trace 关闭或未采样时不保留新增的输出序列。开启并采样的 Attempt 最多保留前 512 个
时间戳，正式统计仍使用完整样本。重试分别保存、同泳道展示；截断和协议收尾用灰色区间，
不伪造 ITL。未发送请求不虚构首输出等待；非流式/非文本不画该区间或 ITL。零间隔保留于
原始输出表，不画成非零宽度。总览仅展示已提交的采样 Attempt，并按时间、Trial、状态和
Turn ID 筛选。选中 Turn 后显示其全部已提交 Attempt 概要，状态与时间筛选不裁剪重试上下文；
逐输出间隔仍仅展示留有时间戳的 Attempt。每页最多 50 个 Attempt，跨页明确标记上下文不完整。

SQLite schema 11 增加 Attempt 的时间戳数组，旧版本立即拒绝，不执行 migration。
核心仍为 9,000 行；没有改变测量点、正式公式、单位、窗口、队列容量或责任分类。

## 初版自动验证

- `uv lock --check`：通过。
- 全量 `uv run pytest -q --tb=short`：845 passed、13 skipped，无 warning。
- 单泳道及最终边界更新后，时间线、结果 HTTP 服务、部署和核心规模专项：35 passed。
- 最后增加精确悬浮耗时后，时间线专项：5 passed。
- `git diff --check`：通过。

专项覆盖 Trace 开关/采样、512 上限与正式统计一致、SQLite/HTTP 往返、失败/取消及重试、
零间隔、多 token/chunk 时 TPOT 与 ITL 的区别、非流式不伪造阶段、只对采样 Attempt 分页。
跳过项目包括需要显式启用的真实模型、真实数据集、外部观测栈和性能守护检查。
本轮没有修改 Go 执行进程。已有真实 Go 执行器的 mock E2E、取消与重试测试通过，
但不将其称为真实推理服务或 GPU 验证。

## 浏览器验证

实际使用 Grafana 11.6.11、Infinity 4.0.0 与内置 State timeline，无新增图表插件。
确认多个请求在同一时间轴重叠、每个 request 单泳道、放大后 ITL 边界可辨、请求区间不
延伸到视窗末尾、图内分页可用。拖动框选会更新 Grafana 的共享 from/to，继续使用相交请求。

时间字段必须先 organize 为 Start、End，再 partitionByValues；否则 Infinity 的字段排序
会把 End 放在前面，破坏区间展示。使用 Grafana 11 的 perPage 控制图内分页。
坐标为毫秒，原始单调 ns 在表中以字符串保留；悬浮文本中的本段耗时直接来自原始 ns 差。

演示为明确标注 MOCK 的合成数据。第二份演示使用不同长度的 ITL，并让 request-03 每个
chunk 对应多个 token：浏览器悬浮实际显示某段 ITL 56 ms、请求 TPOT 19.7802 ms/token。
这验证二者独立显示，不代表真实模型的性能。

## 初版 1% 采样性能对照

这是模式改造前的历史结果。当前 `benchmarks/request_timeline.py` 的 Trace 条件使用固定 100% 采样的 `debug`；这些历史数据不作为当前三模式的开销验收。

运行 `benchmarks/request_timeline.py`，C256、64 chunks、80 events/s、1% Trace sampling，
每种条件预热 3 秒、测量 10 秒，共五轮交错顺序配对。条件为 Trace off、Trace on、
Trace on 加仪表盘查询；第三组每 5 秒执行已有仪表盘查询和四个时间线查询。
所有原始轮次、保护检查、源码 SHA256 和置信区间保存在
`results/request-timeline-20260909/paired-c256.json`，未剔除异常轮次。

| 配对 | 吞吐变化中位数 | TTFT P99 变化中位数 | E2E P99 变化中位数 | 结论 |
| --- | ---: | ---: | ---: | --- |
| Trace off → on | -0.625% | -0.081% | -0.0004% | inconclusive |
| Trace on → 查询 | +0.094% | +0.220% | +0.146% | inconclusive |

所有 15 次运行的正确性、writer、Observation、查询和 event-loop lag 等保护检查通过。
查询周期最大 336.21 ms。吞吐和 TTFT 的 95% bootstrap 区间仍跨过既有 -1%/+2% 门槛，
因此不能宣称无性能回退或零干扰，也没有放宽门槛来获得通过结论。

这是单机 mock 负载的短时配对结果，未验证 C1000、长时间运行或真实推理服务。
计时测量不包含浏览器渲染；查询在独立进程中运行，性能对照期间没有并行 pytest。
最终非流式显示保护、泳道排序与悬浮精度的调整由专项测试和浏览器验证覆盖；
报告中保留对照时的源码 SHA256，不把后续展示调整伪称为逐字节重新测量。


## 请求身份与来源关联补充

泳道现在使用 Trial / Session / Turn 的执行序号（界面从 1 开始），在来源表和悬浮中
显示 Loader 的来源记录顺序及源 Session/Turn ID。执行 Turn ID 保留用于详情跳转。
所有身份关联来自 ResultReader 的 SQLite 查询，不修改收流、计时或 Metrics/Saver 输入。
Attempt 查询通过主键关联已提交 Turn；Turn 尚未提交时保留该 Attempt，明确显示
未提交和完整执行 ID，来源字段为空。不会通过解析 ID 推测来源。

真实 Grafana 页面验证：`Trial 1 / Session 3 / Turn 1` 的悬浮显示来源记录 #103、
`source_session_id=dataset-2`、`source_turn_id=user-1`、ITL 56 ms 和 TPOT 19.7802 ms/token。
来源表中 Session 1 与 Session 7 都对应来源记录 #101，但保持两条独立执行泳道。
此演示依然是 MOCK，不是实际数据集或真实模型结果。

100% 采样与有界输出事件使用 `observation.enabled: true`、`trace_mode: debug`；
未修改默认开关、保留 512 上限。常开试验区分 Trace 开关的整体成本与相同 Trace 设置下
新增持续只读查询的成本。后者才用于单独判断查询的资源干扰。


### 100% 采样发现的导出调度问题

首次五轮 C256、64 chunks、80 events/s、3 秒预热、10 秒测量的对照保存在
`results/request-timeline-20260909/paired-c256-full-sampling.json`。全部 10 次 Trace 开启的运行
触发 Observation 降级，导出队列普通 span 淘汰计数为 4,498–5,173；OTLP export failure、
SQLite writer 和查询错误均为零。两组性能比较均为 inconclusive，不能作为常开通过证据。

最小回归先复现两个原因：导出任务不足一批时固定睡眠，后续数量或字节积压不能唤醒；
单页同步消费导致导出任务直到页末才获得调度。对应新增测试先失败，修复后通过。
现在批量就绪或估计字节达到预算一半时提前唤醒；每个产生 Trace 的记录处理后让出
Observer 事件循环，不等待网络完成。仍使用 2,048 span / 8 MiB 总预算（含 in-flight）、
最多 256 span 每批、普通/优先队列与可见的拥塞淘汰规则，没有扩大队列或调整验收阈值。

单独提前唤醒后同负载仍淘汰 154 个 span；补齐单页协作调度后的复现不再降级，
正式事实与查询均正常。这些单次复现只用于因果定位，不替代最终五轮配对性能验收。
修复位于 Observation 独立进程，未修改请求收发、时间戳、正式指标公式或持久化队列。
最终查询探针还记录实际返回的请求数与输出事件数，避免把空时间线的 HTTP 200 当成负载验证。


## 最终 100% 采样验收

最终代码全量 `uv run pytest -q --tb=short`：852 passed、13 skipped，392.57 秒，无 warning；
`uv lock --check` 与 `git diff --check` 通过。新测试覆盖来源记录映射、重复来源的独立执行泳道、
Turn 尚未提交、数量/字节触发唤醒、页内协作调度，同时保留网络阻塞和 in-flight 总预算测试。
没有修改 Go 进程；没有执行需要外部服务/数据集及显式开关的跳过项。

修复后以相同 C256、64 chunks、80 events/s、100% 采样、3 秒预热、10 秒测量完成五轮交错对照。
性能对照前全量测试已结束，期间没有并行 pytest 或浏览器操作。结果保存在
`results/request-timeline-20260909/paired-c256-full-sampling-fixed.json`；报告内全部被测源码
SHA256 与验收时文件一致。首轮失败对照及两次定位复现均保留，没有剔除失败数据。

| 配对 | 吞吐变化中位数 | TTFT P99 变化中位数 | E2E P99 变化中位数 | 结论 |
| --- | ---: | ---: | ---: | --- |
| Trace off → 100% Trace on | -0.343% | -0.102% | -0.0025% | passed |
| 100% Trace on → 同时持续查询 | -0.218% | +0.238% | -0.0005% | passed |

吞吐配对中位数的 95% bootstrap 区间分别为 [-0.775%, 0.000%] 和 [-0.563%, +0.313%]；
TTFT P99 分别为 [-5.809%, +0.075%] 和 [-0.171%, +0.750%]。均在既有吞吐 -1%、
TTFT/E2E P99 +2% 的验收边界内，未放宽门槛。

15 次运行全部保护检查通过：请求事实正确、writer 无错误、Observation 无降级、查询无错误、
loop lag 与负载占用符合现有要求。五个查询轮次每次实际返回最多 50 个请求和 3,200 个输出事件；
每 5 秒一个查询周期，每周期 23 个 HTTP 查询，其中四个为时间线查询；最大周期耗时 387.49 ms。

这支持在本次负载和机器条件下使用 100% 采样及持续查询，不等于任何环境下零干扰。
尚未覆盖 C1000、长时间运行、真实模型/GPU 或超过 512 输出事件的完整保存。
默认开关仍保留显式启用；100% 采样配置见 `docs/run-observation.md`。
