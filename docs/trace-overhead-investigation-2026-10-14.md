# Trace 开销测试：负载生成器排查与原门槛复测

后续环境稳定化及最新复测见 [Trace 调度尖峰与环境稳定化复测](trace-environment-investigation-2026-10-14.md)。本文件保留该后续实验前的原始结论，不将不同环境数据混入同一配对。

本次排查沿用 20/1000 RPS、并发与 pending 上限 64、每请求 4096 bytes、8 个输出事件、每请求 200 events/s、Observe 10% 采样、1 秒预热及 5 秒测量。数值门槛不变；不通过删除失败轮次、增加队列容量、关闭正式结果路径或改变窗口取得通过结果。

最终版本完整复测的 15 次高载运行实际为 **999.8–1000.2 RPS**，无中止或队列溢出，全部正式事实完整。但严格 Trace 开销验收仍为 **inconclusive**：其中一次调度延迟超出原门槛，CPU 及低载尾延迟的置信区间仍跨门槛。本文保留中间实验，并单列冻结代码后的最终结果，不使用早期较好结果代替最终验收。

## 复现及已确认的问题

关闭请求 Trace、保留基础 Observer，用原 1000 RPS 参数复现三轮：实际发送速率分别为 1000、6.6、999.8 RPS。第二轮触发 `SchedulerOverloaded: Session pending queue exceeded max_pending_sessions=64`。这个复现说明关闭 Trace 也会发生发压失败，不能将该异常归因于 Trace。

已确认并修复的测量及执行问题：

1. **测试脚本绕过生产策略工厂。** 脚本虽然选择 single-turn-open-loop 的 TrialPlan，却直接创建 `reuse_session_arrival=False` 的 StandardTurnStrategy；生产 Plugin 使用 `True`，让单 Turn 的 Session/Attempt 共享一次到达。现在调用 `scheduler.create_strategy()`，不复制 Plugin 策略。实际 `client()` 到 Engine 的回归测试先失败（工厂调用数为 0），修复后通过。
2. **短等待提前唤醒后未检查绝对目标。** RateClock 原来只等待一次。受控测试模拟提前唤醒后，出现 offered 早于 target；另一例等待跨 deadline 后仍返回到达。现在循环复查目标，最短等待 1 ms，避免 uvloop 将极短等待舍入为零并忙等；醒后超过 deadline 即停止。保留原绝对 target 和 catch-up 到达，不重置目标、不丢请求。两例先失败，修复后通过。
3. **测量结束后跳过已准入 Session。** 脚本的 Runner 原来在测量结束后直接返回；Scheduler 仍计入 admitted/completed，Engine 却没有执行和提交对应事实。现在停止产生新 Session 后，由 Engine 正常处理已准入工作。实际 `client()` 的 Runner 调用边界回归测试先失败，修复后通过。收尾完成后在线程中查询 SQLite，核对 admitted/completed Session 与正式 Session/终态 Session 计数，缺失或不一致的实验不能通过验收。

新增诊断保留原 P99 cohort，记录 loop 样本数、测量期内最大延迟、最后一次跨结束边界唤醒的原始时间；结束后的延迟单独标注。Attempt 的 offered-target 最大延迟按预热、测量、drain 分组，保留最大值对应的 target/offered/started 时间。这些 phase 使用 TrialValidity 的 offered cohort；公开窗口指标使用 admitted cohort，不能互相替代。

追加 profile 确认，每请求三个守护 Task 的派发和回收占据到达预算：五轮中，arrival 完成到守护返回的中位数为 0.152–0.161 ms，六秒累计为 1.30–1.46 秒。这是回调派发、父任务恢复、取消和 gather 恢复的合计等待，不等于纯 CPU 或纯 cleanup 时间。标准 asyncio 和 uvloop 的受控测试未发现 Event waiter 或 Task 泄漏。

据此将取消/AttemptGate 失败监听移至 `run_workload`：每个 Trial 只持有两个持续监视任务，正常到达直接等待绝对时钟；删除旧的每请求 `wait_arrival` 和无效的 strategy cancellation 状态。监听只中断尚在产生负载的 producer，不能打断已经开始的 stop 投递；未知外部取消会跳过 stop 投递并进入统一 drain，监听清理复用 `finish_task`，承受重复取消。六个实际 Host 回归覆盖正常无残留、长到达间隔取消、Attempt 过载、满队列 stop 交接、未知外部取消和重复取消清理。

完整回归随后确认共享监听的异常收尾缺陷：内部监听取消 producer 后，已消费的取消计数没有清除；producer 在满队列中投递 stop，随后 Metrics writer 失败、worker 退出时，统一 drain 因 `producer.cancelling()==1` 跳过再次取消，导致 60 秒超时。精确 Host 测试及真实 native Metrics 过载测试均先失败；修复在识别内部停止后清除这次 owned cancel，保留其他外部取消，并防止两个监听重复取消 producer。相同 native 测试恢复到 3.32 秒通过；Metrics/Saver 两种过载测试及 241 项 Scheduler/资源/行数测试通过。该修改未进入正常到达路径，但最终性能验收仍重新运行完整矩阵。

## 根因证据的边界

- 旧完整对比中，1000 RPS 的 off 组实际范围是 **581–1000.8 RPS**；**132.4 RPS 属于 export 组**，三组整体范围才是 132.4–1004 RPS。
- 旧 off 第二轮最大调度延迟 2096.51 ms、loop P99 13.25 ms；Metrics/Saver 峰值 746/515，低于 headroom 2048 和容量 8192。附加 profile 三轮没有观察到 writer headroom 等待，不支持“持续写入反压造成不足”的解释。
- 短停顿后，绝对时钟会保留旧目标并集中补发；有界 Session 队列满时必须失败。这个机制已通过受控时钟确认，但旧 6.6 RPS 轮次未保存失败前完整时间线，不能断言它就是该次异常的触发原因。
- 策略工厂和提前唤醒问题是已证明的实现错误；修复后的重复负载改善是实测。二者不能替代对旧离群轮次的完整因果证明。
- 首次完成的复测仍有 construct 第一轮队列溢出。发压在测量开始约 219 ms 时中止，实际 211 次开始除以完整五秒得到 42.2 RPS，不能解释为持续容量只有 42 RPS。最大调度落后 105.98 ms，loop 最大停顿 8.89 ms，offer 到实际 request start 仅 0.40 ms；1210 次请求和所有正式记录完全一致。证据更符合累计发压落后后补发，尚未证明一次 106 ms 的 event-loop 停顿。
- 同样约 6000 次请求的非 fatal 高载轮中，主进程、loop 线程和独立 Go 夹具 CPU 时间同步接近翻倍；主进程与 Go CPU 的相关系数为 0.9941。当前数据没有核心归属、频率或 QoS 轨迹，不能确认 Apple M4 性能/能效核心调度或温度是原因。未调整机器优先级或硬件策略。

## 负载恢复验证

工厂修复后的五轮实际为 999.8–1000.2 RPS，均无 fatal 或队列溢出，其中一轮 overall 最大调度延迟 10.99 ms，完整资格为 4/5。

时钟修复及分阶段诊断后的五轮实际为 999.8–1001.4 RPS，全部满足原 ±1% 发压门槛；一轮 measurement 调度延迟 19.42 ms，仍按原 10 ms 门槛判不可定。没有以平均 RPS 正常覆盖调度延迟失败。

补齐已准入 Session 的 drain 后，三轮实际为 **999.8、999.8、1000.2 RPS**，三轮 TrialValidity 均通过、无请求失败或溢出。每轮正式 Session、终态 Session、Turn、Attempt 分别为 **6001、6000、6001** 条，与 Scheduler offered/admitted/completed Session 完全一致。这些计数包括预热和 drain；5 秒测量期请求数约为 5000，二者不是同一分母。

进一步采用 Trial 共享监听后的五轮关闭 Trace 基线均完整合格：实际 **999.8–1000 RPS**，measurement 最大调度延迟 **2.28–4.09 ms**，预热及 drain 最大值同样低于原 10 ms 门槛，无中止、请求失败、溢出或事实计数差异。

## 完整三组复测方法

关闭 Trace（off）仍保留基础 Observer；construct 使用同一 Observe 采样策略和真实 Span 构建但关闭 OTLP 网络导出；export 完整导出到独立 Go OTLP 接收夹具。三组都使用生产 Scheduler/Engine/Rust HTTP/Metrics/SQLite，按原顺序轮换、每个速率五轮配对，共 30 次运行。

```bash
uv run --extra observation python -m benchmarks.observer_overhead \
  --request-rates 20 1000 --concurrency 64 --chunks 8 --output-rate 200 \
  --trace-mode observe --sample-rate 0.1 --rounds 5 --warmup 1 --duration 5 \
  --output benchmarks/reports/trace-overhead-final-cleanup-2026-10-14.json
```

验收门槛：实际 RPS 偏差 ≤1%，吞吐下降 ≤1%，TTFT/TPOT/E2E P99 增加 ≤2%，主压测进程 CPU-seconds 相对增加 ≤5%；loop P99 ≤10 ms，正式 TrialValidity 保留 overall 最大调度延迟 10 ms。Trace 丢失、导出失败、空 Span、无 Attempt Span、正式事实缺失或计数不一致均不能接受。配对 bootstrap 95% 区间跨门槛仍判 inconclusive。

## 共享监听版本复测结果（异常收尾修复前）

本节对应 `trace-overhead-shared-guards-2026-10-14.json`。完整回归发现并修复上述异常收尾缺陷后，源文件指纹改变，本节数据保留为中间证据，最终验收以 `trace-overhead-final-cleanup-2026-10-14.json` 为准。

30 次测试全部完成，无 fatal、请求失败、取消、队列溢出、观察事件丢失或导出失败。实际发送速率全部满足原 ±1% 门槛；正式负载资格为 29/30，通过平均速率门槛不等于通过全部调度门槛。

| 目标 RPS | Trace 组 | 实际开始请求/s 范围 | 完整负载资格 | measurement 最大调度延迟范围 | loop P99 范围 |
| --- | --- | --- | --- | --- | --- |
| 20 | off | 20–20 | 5/5 | 2.40–3.46 ms | 2.30–2.65 ms |
| 20 | construct | 20–20 | 5/5 | 2.41–3.26 ms | 2.24–2.63 ms |
| 20 | export | 20–20 | 5/5 | 2.62–3.24 ms | 2.28–2.67 ms |
| 1000 | off | 999.8–1000 | 5/5 | 2.25–6.10 ms | 0.96–1.26 ms |
| 1000 | construct | 999.8–1000.4 | 4/5 | 2.83–21.09 ms | 1.11–3.56 ms |
| 1000 | export | 999.8–1000 | 5/5 | 2.24–4.82 ms | 1.03–1.76 ms |

construct 第 2 轮 measurement 最大调度延迟 21.085583 ms，超过原 10 ms；同一时段 loop 最大延迟 34.4225 ms，仍保留为 `load_not_qualified`。该轮平均实际 RPS 为 999.8，没有中止；TTFT P99 为 15.280792 ms，不能据此声称 Trace 自身导致约两倍尾延迟增加。该轮没有被删除或换成较好样本。

| 目标 RPS | 配对比较 | 原门槛结论 | 未通过判定的原因 |
| --- | --- | --- | --- |
| 20 | off → construct | inconclusive | TTFT P99 的 95% 区间为 −7.36% 至 +11.18%，跨 +2% 门槛 |
| 20 | construct → export | inconclusive | CPU 的 95% 区间为 −7.83% 至 +10.34%，跨 +5% 门槛 |
| 20 | off → export | passed | 所有门槛及完整负载资格通过 |
| 1000 | off → construct | inconclusive | construct 第 2 轮不合格；TTFT/E2E/CPU 区间跨门槛 |
| 1000 | construct → export | inconclusive | construct 第 2 轮不合格；CPU 区间跨门槛 |
| 1000 | off → export | inconclusive | CPU 的 95% 区间为 −11.67% 至 +68.31%，跨 +5% 门槛 |

1000 RPS 的 off → export 五轮全部具备完整负载资格，其配对中位数变化及 95% 区间为：

| 指标 | 中位数变化 | 95% 区间 | 对应门槛 |
| --- | --- | --- | --- |
| 实际开始请求/s | 0.000% | −0.020% 至 +0.020% | ±1% |
| 完成请求/s | +0.020% | −0.040% 至 +0.020% | 下降 ≤1% |
| TTFT P99 | +0.175% | −0.618% 至 +0.418% | 增加 ≤2% |
| TPOT P99 | −0.006% | −0.190% 至 +0.100% | 增加 ≤2% |
| E2E P99 | −0.035% | −0.127% 至 +0.062% | 增加 ≤2% |
| 主进程 CPU-seconds | +2.558% | −11.673% 至 +68.309% | 增加 ≤5% |

CPU 第 4 轮 off 为 3.166243 s、export 为 5.329058 s；该轮偏差不能用配对中位数 +2.558% 掩盖。高载 construct CPU 的配对中位数增加 23.34%，单点超过门槛，但区间 −6.57% 至 +56.90% 且含不合格负载轮，最终仍是 inconclusive，不能宣称已证明稳定回归或已验收通过。

最终 15 次高载运行的主进程 CPU 与 loop 线程、独立 Go 夹具 CPU 相关系数分别为 0.99791、0.99438；loop/main CPU 比例为 32.95%–34.62%。这与前一版完整复测中的共同波动一致，支持存在随时间变化的共同环境因素，但相关性不能证明具体系统原因，也不能替代原 CPU 门槛。

所有轮次的正文、生产源文件、native、harness 和 Go fixture 指纹分别只有一个值。低载每轮正式 Session/Turn/Attempt/终态 Session 为 121；高载为 6000–6001，Scheduler 与 SQLite 完整计数一致，包括预热及 drain。construct/export 每轮实际处理的请求 Span 分别为低载 15、高载 603；export 每轮处理与导出的总 Span 相等，低载 38–42、高载 1797–1870。Span 总数受观察到的生命周期/批次边界影响，不能当作 token 数。

本轮结论是：目标发压和队列中止问题得到改善，完整三组对比已按原门槛重跑；严格开销验收仍因一次调度延迟超标及 CPU/低载尾延迟的不确定区间而未全部通过。需要进一步稳定测试环境并增加独立重复实验，才能消除这些不确定性；当前证据未证明具体操作系统核心调度或温度原因。

## 异常收尾修复后最终结果

最终证据为 `trace-overhead-final-cleanup-2026-10-14.json`，30 次运行全部结束、测量期间代码冻结。前一节的 off → export 低载通过结果属于旧指纹，不能作为这一版本的验收结论。

| 目标 RPS | Trace 组 | 实际开始请求/s 范围 | 完整负载资格 | measurement 最大调度延迟范围 | loop P99 范围 |
| --- | --- | --- | --- | --- | --- |
| 20 | off | 20–20 | 5/5 | 2.28–3.44 ms | 2.19–2.48 ms |
| 20 | construct | 20–20 | 5/5 | 2.19–3.23 ms | 2.34–2.59 ms |
| 20 | export | 20–20 | 5/5 | 2.38–7.33 ms | 2.26–2.64 ms |
| 1000 | off | 999.8–1000 | 5/5 | 1.88–6.90 ms | 1.05–1.98 ms |
| 1000 | construct | 999.8–1000.2 | 4/5 | 2.27–19.28 ms | 1.07–2.17 ms |
| 1000 | export | 999.8–1000 | 5/5 | 2.87–6.69 ms | 1.03–2.01 ms |

全部 30 次满足实际 RPS ±1% 门槛，无 fatal、请求失败、取消、队列溢出或正式事实缺失。完整负载资格仍为 29/30：construct 第 4 轮 measurement 最大调度延迟 **19.275875 ms**，违反原 10 ms 门槛；同期 loop 最大延迟 **16.095041 ms**，loop P99 **2.168708 ms**。该轮原样保留为 `load_not_qualified`，不将平均速率通过当作调度准确性全部通过。

| 目标 RPS | 配对比较 | 最终结论 | 影响判定的原因 |
| --- | --- | --- | --- |
| 20 | off → construct | inconclusive | TTFT P99、CPU 的区间跨门槛 |
| 20 | construct → export | inconclusive | TTFT/E2E P99、CPU 的区间跨门槛 |
| 20 | off → export | inconclusive | TTFT/E2E P99、CPU 的区间跨门槛 |
| 1000 | off → construct | inconclusive | construct 第 4 轮负载未合格，TTFT/E2E P99、CPU 区间跨门槛 |
| 1000 | construct → export | inconclusive | 各数值区间通过，但 construct 第 4 轮负载未合格 |
| 1000 | off → export | inconclusive | CPU 区间跨门槛 |

最终 1000 RPS 的 off → export 五轮全部负载合格，吞吐和延迟均通过原门槛：

| 指标 | 配对中位数变化 | bootstrap 95% 区间 |
| --- | --- | --- |
| 实际开始请求/s | +0.020% | −0.020% 至 +0.020% |
| 完成请求/s | −0.040% | −0.040% 至 +0.060% |
| TTFT P99 | −0.153% | −0.543% 至 +0.962% |
| TPOT P99 | +0.018% | −0.049% 至 +0.043% |
| E2E P99 | −0.012% | −0.015% 至 +0.112% |
| 主进程 CPU-seconds | +3.035% | −6.667% 至 +12.113% |

CPU 中位增幅低于 5%，但区间上限高于 5%，因此不能通过。off → construct CPU 中位增加 **7.004%**，区间 **+1.710% 至 +10.896%**，同样不能宣称满足门槛或已证明稳定超标。20 RPS 的 off → export TTFT P99 中位增加 **4.981%**，区间 **−4.450% 至 +50.902%**；小样本尾部与环境波动仍妨碍 +2% 门槛的严格判定。

最终 15 次高载的主进程 CPU 与 loop 线程、独立 Go 夹具 CPU 相关系数分别为 **0.99898、0.99672**；Go CPU 范围为 **1.493–2.554 s**。共同的时间变化仍存在，不能据此确认具体 OS、核心归属或温度原因。测试没有改变系统优先级或硬件策略。

逐轮校验确认：正式 Session/Turn/Attempt/终态 Session、Trial offered/admitted/completed、transport.started 和 Go 请求数完全一致，Observer 全部完成、drop/export failure 为零。正文、生产源文件、native、harness 与 Go fixture 各有且只有一个指纹；生产源文件 SHA256 为 `68ff27f071bd7ccd50a4aa978645defb4bf46c965339cb83c1e393f4d9cd4189`。construct/export 每轮请求 Span 均为低载 15、高载 603；construct 总 Span 范围低载 40–44、高载 1779–1835 且导出为零，export 总 Span 范围低载 40–42、高载 1789–1846，逐轮 processed 与 exported 相等。

负载生成器达不到目标 RPS 的现象已在最终重复实验中消除；仍未解决的是偶发调度延迟超标和开销置信区间过宽。旧 6.6/42.2 RPS 中止的具体触发原因没有完整时间线，不能把恢复后的结果写成已证明每个旧离群事件的根因，也不能保证所有机器及负载下都不再出现。

## 代码验证

- `uv lock --check` 通过，未新增依赖。
- 所有修改的 Python 文件 Ruff 检查及 `git diff --check` 通过。
- `uv run pytest`：**1743 passed、47 skipped、0 failed，无 warning**，384.22 秒。跳过项依赖显式开启的外部数据或服务条件。
- `PERF_BENCHMARK_REAL_E2E=1 uv run pytest -q tests/e2e/test_openqa.py -k real_ollama`：本机 `qwen3.5:0.8b` 的真实请求验证 **2 passed、5 deselected**，131.28 秒，无 warning。此项验证实际生产执行与结果闭环，不替代上述受控夹具的 Trace 开销对照，也不代表 vLLM/SGLang 内部 Trace 验收。
- 核心代码物理行数为 **10189**，原 10200 硬门槛未变。

首次完整回归的 2 个失败均已处理：诊断 mock 同步补充 `session_clock=None`；Metrics 过载超时由上述已消费取消计数问题修复。没有通过增加 timeout、删掉异常测试、扩大队列或改写事实使回归通过。

本轮未 commit 或 push；原有 `AGENTS.md` 修改保留。原始 JSON/JSONL 和测试日志均在被忽略的 `benchmarks/reports/`，不加入 Git。

## 证据保留与有效性

以下文件保留在本地 `benchmarks/reports/`，不加入 Git：

- `trace-generator-repro-before-2026-10-14.jsonl`：原实现三轮复现。
- `trace-generator-repro-factory-2026-10-14.jsonl`：仅工厂修复后五轮。
- `trace-generator-profile-2026-10-14.jsonl`：三轮附加诊断，带 profile，不能作为开销验收。
- `trace-generator-baseline-final-2026-10-14.jsonl`：时钟修复后的五轮；其 Session 收尾绕过问题尚未修复，不用于最终验收。
- `trace-generator-baseline-drain-2026-10-14.jsonl`：Session drain 修复后三轮；成功路径已完整提交事实。
- `trace-overhead-observe-10pct-retest-2026-10-14.json`：在收尾问题发现后停止的 16 轮，不用于验收。
- `trace-overhead-observe-10pct-retest-final-2026-10-14.json`：计数移到资源关闭后的改动前停止的 5 轮，不用于验收。
- `trace-overhead-observe-10pct-verified-2026-10-14.json`：第一轮完成的 30 次复测，仍重现一次中止与调度延迟超标；作为追加调度优化前的完整证据保留。
- `trace-generator-arrival-probe-2026-10-14.jsonl`：五轮到达/守护任务分段 profile，不能作为性能验收。
- `trace-generator-shared-guards-baseline-2026-10-14.jsonl`：Trial 共享监听后五轮关闭 Trace 基线。
- `trace-overhead-shared-guards-2026-10-14.json`：追加优化后的完整三组原参数复测。
- `trace-overhead-final-cleanup-2026-10-14.json`：异常收尾修复及代码冻结后的最终三组原参数复测。

执行期间不并行运行 pytest 或其他性能实验。最终比较核对正文、fixture、harness 与源文件指纹，不将早期诊断轮次拼入最终对比。测试平台为本机 Apple M4、10 个 CPU、CPython 3.12.9、uvloop 0.22.1；不包含 vLLM/SGLang 内部 Span、GPU 争用或远端生产 Collector 的开销验收。
