# Trace 调度尖峰与环境稳定化复测

本轮继续排查上一轮 construct 的 19.275875 ms 调度延迟和跨模式 CPU 波动。保持原验收门槛，不 commit 或 push。此前证据与实现修复见 [负载生成器排查](trace-overhead-investigation-2026-10-14.md)。

最新30次复测中，**1000 RPS 的 off → construct、construct → export、off → export 三项对比均严格通过原门槛**。主进程CPU为3.060–3.207秒，未再出现接近翻倍的波动；overall调度最大值为7.547875 ms。20 RPS仍不可判定，不能宣称所有负载下Trace验收通过。

## 已确认的时间线与排除项

旧坏轮中，scheduler target 比 loop expected 早 4.31975 ms；request offered 比 loop monitor 恢复早 1.138916 ms。19.275875 ms 调度落后与 16.095041 ms loop 停顿发生在同一窗口；offered 到 native request started 另有 13.10075 ms。平均 RPS 正常不能掩盖这次调度不合格。

旧轮没有批次/GC 原始时间线，不能倒推它的唯一触发原因。本轮确认 `ExecutionEngine.open()` 原本在运行期间禁用 CPython cyclic GC，`close()` 恢复；三轮新增诊断的测量窗口均没有 GC 事件。因此主进程 cyclic GC 不再列为该单 Engine 场景的候选原因。引用计数释放、后台线程争用和系统调度不能用这个结论一起排除。

仅在已有 `--profile` 中增加有界时间线：沿用现有 GC 和 writer 包装，记录 wall/thread CPU、线程 ID、≥1 ms 批次和≥5 ms loop gap。诊断记录明确 `formal_result_claim=False`，不进入正式开销验收。所有阈值只是诊断保存粒度，未修改验收标准；GC、采样、队列、正式事实和指标公式均未改变。

暂停环境下的三轮 construct 诊断实际为 1000、999.6、999.4 RPS，measurement 最大调度延迟 3.88375、4.556167、1.999041 ms；loop 最大延迟 1.5895、1.157208、1.140291 ms。没有 GC 或≥5 ms loop gap。Metrics 批次最大线程 CPU 仍约19–21 ms，但未造成同样的 loop 停顿，不能把批次 wall span 或 CPU 时间直接当作连续持有 GIL 的时长。

## 环境竞争与可逆控制

当前发现 PyCharm 的同仓库 `chatter observe --repo=<本仓库> --analytics=true` 分析子进程持续消耗约一个 CPU 核心，且会重启换 PID。CodeGraph 当次闲置；测试期间停止检索、索引、编译、测试集和报告预览。

`benchmarks.trace_environment` 使用已有 psutil，在独立 driver 的 1 Hz 线程中观察环境；只暂停当前 UID、完整 argv、当前仓库、PyCharm 父进程和创建时间都匹配的 chatter 子进程。不会暂停 IDE 主进程、WindowServer、虚拟机或安全进程。已停止进程保持原样；恢复前重新检查 PID/创建时间，不对 PID 重用后的进程发信号。命令结束或异常退出时恢复本轮暂停的进程，并保存审核记录。

未修改 nice、QoS、电源模式、优先级或 OS 持久配置。机器为 AC 供电、lowpowermode=0，无已记录热/性能警告；这不能证明 CPU 频率或 P/E 核分配恒定。[Apple QoS 文档](https://developer.apple.com/library/archive/documentation/Performance/Conceptual/power_efficiency_guidelines_osx/PrioritizeWorkAtTheTaskLevel.html) 说明 QoS 会影响调度、CPU/I/O 吞吐和计时延迟，当前没有用提高优先级替代环境排查。

## 正常后台 → 暂停 → 恢复对照

三个阶段使用相同采样器和相同生产路径：1000 RPS、并发/pending 64、4096 bytes、8 个输出事件、200 events/s/request、1 秒预热和5秒测量。off 保留基础 Observer，关闭请求 Trace。全部11轮正式负载资格通过，计数包括预热与 drain。

| 环境 | 轮数 | 主进程 CPU-seconds 范围 | CPU 中位数 | 独立 Go CPU 中位数 | measurement 最大调度延迟 |
| --- | --- | --- | --- | --- | --- |
| 正常后台 | 3 | 3.300–3.557 s | 3.318195 s | 1.546120 s | 3.087166 ms |
| 暂停分析子进程 | 5 | 3.060–3.159 s | 3.094300 s | 1.459944 s | 3.871500 ms |
| 恢复分析子进程 | 3 | 3.292–3.535 s | 3.399494 s | 1.567992 s | 3.007875 ms |

同开销环境采样观察到 chatter CPU：正常后台63.18秒中约56.46 CPU-seconds，暂停阶段为0，恢复63.25秒中约62.69 CPU-seconds。恢复审核成功，没有错误。暂停后主进程 CPU 中位数降低约6.7%，恢复后回升约9.9%；这支持它是可重复的环境干扰因素，不能证明它唯一解释了旧19.3 ms或此前CPU近翻倍。

采样器不是零开销：三个阶段的 driver 采样 CPU 分别为1.338、2.553、1.329秒，约占一个核心2.1%–2.5%，各阶段使用相同方法。它独立于正式 load generator，仍消耗共享机器资源；结果报告保留这个限制。

## 正式复测方法与门槛

冻结代码后，在同一个暂停环境中运行三组轮换配对实验。初始复测保持20/1000 RPS、每速率5轮、1秒预热和5秒测量，共30次；诊断标志关闭，不将上述11轮或profile混入最终配对。

```bash
uv run --extra observation python -m benchmarks.trace_environment \
  --report benchmarks/reports/trace-env-matrix-quiet-2026-10-14.json -- \
  uv run --extra observation python -m benchmarks.observer_overhead \
  --request-rates 20 1000 --concurrency 64 --chunks 8 --output-rate 200 \
  --trace-mode observe --sample-rate 0.1 --rounds 5 --warmup 1 --duration 5 \
  --output benchmarks/reports/trace-overhead-environment-quiet-2026-10-14.json
```

验收门槛保持：实际 RPS ±1%；吞吐下降≤1%；TTFT/TPOT/E2E P99 增加≤2%；主进程 CPU-seconds 增加≤5%；loop P99≤10 ms；正式 TrialValidity overall 最大 scheduler lag≤10 ms。正式事实必须完整，Trace 无丢失、导出失败或空请求 Span。配对 bootstrap95%区间跨门槛仍为 inconclusive，不删掉离群轮次。

## 冻结版本30次完整复测

| 目标 RPS | Trace组 | 实际开始请求/s | 主进程CPU-seconds范围 | measurement最大调度延迟范围 | 正式负载资格 |
| --- | --- | --- | --- | --- | --- |
| 20 | off | 20–20 | 0.533–0.575 s | 2.296–2.869 ms | 5/5 |
| 20 | construct | 20–20 | 0.518–0.542 s | 2.818–8.050 ms | 5/5 |
| 20 | export | 20–20 | 0.481–0.559 s | 2.610–3.248 ms | 4/5 |
| 1000 | off | 999.6–1000 | 3.060–3.207 s | 1.975–4.672 ms | 5/5 |
| 1000 | construct | 999.8–1000.2 | 3.094–3.135 s | 2.180–2.600 ms | 5/5 |
| 1000 | export | 1000–1000.2 | 3.107–3.140 s | 1.941–7.548 ms | 5/5 |

1000 RPS三个配对的CPU中位增幅和95%区间均满足原≤5%门槛：

| 配对 | CPU中位增幅 | 配对bootstrap95%区间 | 完整结论 |
| --- | --- | --- | --- |
| off → construct | +1.432% | −3.521% 至 +1.779% | passed |
| construct → export | +0.212% | +0.043% 至 +1.251% | passed |
| off → export | +1.525% | −2.314% 至 +1.922% | passed |

off → export的1000 RPS完整对比：

| 指标 | 配对中位变化 | 95%区间 | 原门槛结论 |
| --- | --- | --- | --- |
| 实际开始请求/s | +0.020% | 0.000% 至 +0.040% | 通过±1% |
| 完成请求/s | 0.000% | −0.020% 至 +0.040% | 通过下降≤1% |
| TTFT P99 | +0.232% | +0.019% 至 +0.290% | 通过增加≤2% |
| TPOT P99 | +0.019% | −0.065% 至 +0.113% | 通过增加≤2% |
| E2E P99 | +0.031% | −0.067% 至 +0.117% | 通过增加≤2% |
| 主进程CPU-seconds | +1.525% | −2.314% 至 +1.922% | 通过增加≤5% |

20 RPS三项结论仍为inconclusive。export第4轮的**预热**调度最大延迟为44.275875 ms，违反原overall 10 ms门槛；measurement最大仅2.698833 ms，不能据此删除预热超限。off → construct的TTFT区间为−25.946%至+7.352%；construct → export的TTFT及CPU区间跨门槛；off → export的TTFT区间为−25.200%至+2.210%。该轮和所有置信区间原样保留，未补换样本或放宽阈值。

全部30次正式记录完整，无fatal、请求失败、取消、writer错误、Trace丢失或导出失败；Scheduler各层计数、SQLite正式记录、transport.started和Go请求数逐轮一致。正文、生产源文件、native、harness及Go fixture各只有一个指纹。实际请求数包含预热和drain：低载每轮121个，高载6000–6001个，不等于5秒测量期的100/约5000请求。

## 环境审核与结论边界

本轮driver共652.49秒，采样CPU17.550秒，约一个核心2.69%；该开销独立于主压测进程，但仍竞争共享资源。采样有界保存最近600条，29条早期CPU快照已覆盖，报告明确`samples_dropped=29`；信号审核没有丢失。

两次匹配的chatter启动后分别在26.977秒和450.936秒被暂停。首个已在测试期间退出，第二个在结束时成功恢复；没有恢复错误。审核的绝对perf_counter时间与测量窗口对齐后，**15次1000 RPS的预热和测量均未与已知子进程的创建至暂停间隙重叠**。首次20 RPS construct的测量与初次识别前约0.313秒的短暂子进程活动重叠，因此不能把整个低载组描述成完全无这项干扰。可用快照中的chatter CPU为0，也不能覆盖已覆盖的早期快照或两次扫描之间的全部短活动。

20 RPS预热44.3 ms超限发生在首个chatter已暂停期间，说明暂停它并未消除所有偶发调度因素。本轮没有对这一新尖峰保存侵入式profile，不能唯一归因于冷初始化、后台GIL或OS调度。旧19.3 ms同样没有完整时间线；已证明环境竞争可重复影响CPU，并在高载完整重复实验中恢复到原门槛内，未证明其唯一解释每个旧异常。

本次通过范围是本机、该生产执行路径及独立Go夹具、Observe10%采样、当前64并发/pending及1000 RPS负载。它不证明Debug100%模式、远端Collector、vLLM/SGLang内部Span或所有桌面环境都满足相同门槛。

## 代码验证

- `uv run pytest`：**1765 passed、47 skipped、0 failed，无 warning**，362.73秒。
- 本轮修改的Python文件Ruff检查、`uv lock --check`及`git diff --check`通过，未新增依赖。
- 18项环境控制测试验证精确进程身份、已停止进程保留、PID重用、重启发现、失败恢复和嵌套session中断清理。
- 4项诊断测试验证有界GC/批次/loop时间线、GC策略快照及原行为保留；实际接入的8项相关测试通过。
- 生产执行链没有改动，核心行数仍10189；本轮没有重复修改前已通过的真实Ollama验证，也未将它计作本轮新证据。

控制实验之后补充了包装器的中断清理和绝对时间审核字段，采样及目标进程选择方法未改变。正式30次矩阵使用单一冻结包装器，SHA256为`572fa59f99a41bab440f0b9dd50850523187584b2a08990edfc0ef7582c8565d`；不把控制实验或profile拼进配对结论。

## 本地证据

原始实验和环境审核保存在被忽略的 `benchmarks/reports/`，不加入 Git：

- `trace-env-{before,quiet,restored}-2026-10-14.json`：正常、暂停、恢复环境采样与信号审核。
- `trace-env-baseline-{before,quiet,restored}-2026-10-14.jsonl`：11轮完整生产基线。
- `trace-env-profile-2026-10-14.json`、`trace-env-construct-profile-2026-10-14.jsonl`：三轮有界时间线诊断，不作为验收数据。
- `trace-env-matrix-quiet-2026-10-14.json`：最终矩阵环境采样与暂停/恢复审核。
- `trace-overhead-environment-quiet-2026-10-14.json`：冻结版本30次三组复测及完整配对结论。

本轮没有改变生产 GC 策略、测量窗口定义、指标公式、队列容量或任何验收标准；没有 commit、push。原有 `AGENTS.md` 及其他未提交修改保留。
