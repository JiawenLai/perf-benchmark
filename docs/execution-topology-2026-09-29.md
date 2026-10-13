# C1000/4：执行分片与成熟 HTTP 压测工具对照

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

## 范围与决策问题

基线提交 `bf58bee8`，本轮只修改 `benchmarks/` 诊断入口与对应测试，不修改产品运行拓扑、指标公式、8192 记录容量、100 条批次或 SQLite 权威结果。工作区源码摘要与原生二进制摘要随原始记录保存。

需要回答：现有单执行进程自身能否维持 C1000；增加执行进程是否有必要；Locust/JMeter 在相同 HTTP fixture 下的实际行为；完整结果路径如何延迟下一请求。

**所有新对照都是诊断，不能作为完整事实持久化的正式容量验收。** 其中执行分片显式丢弃结果，仅用于隔离；Locust/JMeter 不生成本项目的 Attempt/Turn、精确指标及 SQLite 结果。没有恢复旧结果进程，也没有添加生产依赖。

## 可复现入口

所有实验独占、串行运行，不与测试或编译负载重叠；每次 CLI 的 Go 构建位于预热之前。

```bash
uv run python -m benchmarks.execution_workers --scenario full --workers 1 --concurrency 1000 --chunks 4 --rate 20 --warmup 5 --duration 20 --repetitions 1 --json
uv run python -m benchmarks.execution_workers --scenario native --workers 1 --concurrency 1000 --chunks 4 --rate 20 --warmup 5 --duration 20 --repetitions 1 --json
uv run python -m benchmarks.external_load --tool locust --locust-python /tmp/external-load-locust-env/bin/python --output /tmp/locust-new-round
JAVA_HOME='/tmp/external-load-tools/jdk-21.0.12.1+1/Contents/Home' uv run python -m benchmarks.external_load --tool jmeter --jmeter /tmp/external-load-tools/apache-jmeter-5.6.3/bin/jmeter --output /tmp/jmeter-new-round
uv run python -m benchmarks.client_saturation --scenario full --concurrency 1000 --chunks 4 --rate 20 --warmup 5 --duration 20 --repetitions 1 --identity-mode prepared --profile --writer-diagnostics --json
```

- 执行 worker 顺序 `1,2,4,4,2,1,1,2,4`，全局并发始终 1000，按 worker 数拆分；每个子进程完成准备后，由父进程统一启动 fixture 测量窗口。
- 外部工具顺序 `Locust,JMeter,JMeter,Locust,Locust,JMeter`。Locust 2.46.6、JMeter 5.6.3、临时 Adoptium JDK 21.0.12.1+1；工具装在 `/tmp`，不进入项目依赖。
- fixture：4 chunks、20 events/s，预热 5 秒、测量 20 秒；同一准备请求正文 4185 bytes，SHA256 `a6ba36125220ce3acd7a8f912a818f69f79b609f7840fa1790a4d703de186be9`。
- 每轮保留命令、返回码、stdout/stderr、工具版本、源码摘要、服务端统计及资源样本。输出目录必须不存在，避免覆盖失败轮次。
- worker 延迟从原始请求样本合并后计算分位数，不平均多个 P99。子进程失败、窗口或正文摘要不同均报告错误。

## 对比边界

| 入口 | 执行与结果职责 | 时间与资源边界 |
| --- | --- | --- |
| full execution workers | 真实 Engine、Scheduler、Executor；关闭 Metrics/Saver 工作 | HTTP 在途按原始区间裁剪；TTFT/E2E 为本项目原始计时；父进程与所有 worker 同时采样 CPU/RSS |
| native minimum | Python 驱动原生 HTTP 最小入口 | 仍有 Python 驱动，不能称作纯 Rust 上限 |
| Locust FastHttpUser | 每用户连接复用；收完 HTTP 后校验 SSE 内容、usage 和 DONE；内存聚合 | 完成窗口吞吐；P99 是 Locust 分桶值；无 TTFT/ITL；在途含 HTTP 客户端调用边界 |
| JMeter non-GUI | Java 用户线程、HTTP sampler、完整响应比对、缓冲 CSV JTL | 毫秒 HTTP elapsed、完成窗口 P99；墙钟与 fixture 时钟按控制请求中点对齐，保留 RTT 不确定性 |
| full profile | 完整事实与 SQLite，启用侵入式采样 | 只用于延迟分解，不能与无采样轮次直接评分 |

外部工具资源采样周期 100 ms，报告实际采集时间、边界偏移及缺失进程观测；RSS 是同一采样时刻的进程树总和。它们不包含 fixture，也不是操作系统精确高水位。worker 对照包含父进程与全部 worker，不包含资源采样进程和 fixture。

## 成熟实现中可以借鉴什么

- [Locust distributed](https://docs.locust.io/en/stable/running-distributed.html)：worker 执行完整用户，master 汇总统计。它说明执行可分片，但我们是否需要分片必须由执行隔离实验决定。其[统计实现](https://github.com/locustio/locust/blob/master/locust/stats.py)采用响应时间分桶，不能替代现有精确分位数合同。
- [JMeter AsynchSampleSender](https://github.com/apache/jmeter/blob/master/src/core/src/main/java/org/apache/jmeter/samplers/AsynchSampleSender.java)：有界异步批次发送，把结果交接与网络采样拆开；[远程发送模式](https://jmeter.apache.org/usermanual/remote-test.html#sendermode)有 stripped/batch/statistical 等不同信息保留量，不能默认等价于逐 Attempt 持久化。
- [AIPerf 架构](https://docs.nvidia.com/aiperf/dev/architecture-internals/architecture-of-ai-perf)：请求 credits、执行与 record processing 分离。可借鉴的是请求名额与结果处理责任分离；可靠队列容量、在途计数、失败和提交屏障仍必须符合本项目合同。
- [wrk 请求完成路径](https://github.com/wg/wrk/blob/master/src/wrk.c)：完成后快速重新注册发送工作。启发本项目直接测量完成→名额释放→下一次实际发送，而非只看总吞吐。
- [vLLM Rust bench](https://github.com/vllm-project/vllm/blob/main/rust/src/bench/README.md)：原生 HTTP 执行与类型化解析可以减少语言边界操作；需要保留本项目的重试、取消、流式时间点和指标定义。

**不能照搬的“提速”**：丢弃逐请求事实、无界结果缓存、写入失败继续成功、改成近似统计却不标明、改变测量窗口。工具吞吐差异也不能直接归因于语言差异。

## 请求补充诊断的含义

`--profile` 按 Scheduler worker 的 ContextVar 关联连续请求，即使执行发生于不同 asyncio Task 也能关联；每条 trace 有 Turn ID 和 Attempt。lane 内错开抽样，最多保存 4096 条完整 trace，尾部不完整与溢出计数单独报告。

分段为：原生响应完成 → runtime 返回 → 名额释放 → 下次 prepare 开始 → prepare 完成 → 原生实际发送。另记录结果余量等待、release 返回、settlement 被观察到、close_session 返回。

`runtime 返回` 包含 native→Python 适配及基准观察，不等于首次获取 GIL；settlement 的 done callback 是观察上界，不声称是 Rust 正文实际释放时刻；close_session 返回也不等于全部后台资源结清。各段只做诊断，不改正式请求时间戳。

## 归因与下一步约束

在本轮配置下，单执行 worker 自身已经接近 fixture 上限，增加执行 worker 的收益不足以支持生产分片。优先保留一个执行进程，把可靠结果消费作为下一条优化主线。

完整路径诊断必须区分两类成本：

1. 结果队列容量不足时的显式等待。这是有界可靠交接的实际反压，不能删除等待、隐藏在途或扩大队列来宣称改善。
2. 结果处理与请求处理并行时的资源竞争。原生完成→runtime 返回的墙钟差包含 Python 适配、运行时调度和诊断观察；不能把它全部标成 GIL 等待。

因此不能直接把“多 worker 的其他工具很快”转换成“本项目增加执行进程”。需要先用相同 100 条批次、8192 容量对照线程与现有诊断结果 owner，排除此前 512 条批次及 checkpoint 设置混杂。即使结果 owner 原型变快，也须通过故障、取消、提交水位、全部事实对账和长测后才可进入生产。

### 接下来的最小架构闭环

- 执行侧：保持现有 Scheduler/Engine/Rust HTTP，保留请求名额与资源释放的责任，不新增执行 shard。
- 结果侧：只选择一个 Metrics + Saver owner，计算完成后直接交给同 owner 的 Saver；批次序号、实际在途容量、消费与提交水位显式记录。
- 交接：结果余量通知由消费/失败/关闭驱动；HTTP 完成与提交确认不能混成同一语义。允许独立通知，始终保持有界且可失败的可靠结果路径。
- 消费能力：按真实提交事实量与记录量评估至少 1.3 倍持续能力；独立存储容量通过才保留 SQLite，否则按既定方案评估类型化字段、索引及写放大。没有证据前不切换数据库。
- 验收：每次只改变一个维度，先完整短测三轮，再控制组、长测、Observation/读取配对和生命周期故障验收；诊断配置不加入正式用户选项。

TypeSafe 仍只适合离线候选字段判断与人工确认，不进入 SSE、ID、指标公式、容量资格或交接控制。

## 本机实测

环境：Apple M4，10 个逻辑核，16 GiB RAM，macOS 26.6.2 / arm64。固定20秒窗口；CPU为进程CPU秒，不是百分比。下表全部逐轮数据保留，未剔除慢轮。

### 执行分片（无可靠结果消费）

| 轮次 | req/s | HTTP平均在途 | TTFT P99 ms | E2E P99 ms | CPU s | RSS MiB |
|---|---:|---:|---:|---:|---:|---:|
| workers-1-1 | 4967.65 | 994.18 | 50.313 | 200.378 | 27.37 | 299.30 |
| workers-2-2 | 4950.45 | 991.07 | 50.571 | 201.167 | 32.10 | 493.52 |
| workers-4-3 | 4979.60 | 995.59 | 50.981 | 201.379 | 36.32 | 806.56 |
| workers-4-4 | 4979.40 | 995.85 | 50.362 | 200.495 | 39.68 | 820.50 |
| workers-2-5 | 4974.05 | 996.79 | 50.296 | 200.416 | 32.10 | 508.22 |
| workers-1-6 | 4931.15 | 986.69 | 50.987 | 201.452 | 29.17 | 321.44 |
| workers-1-7 | 4890.95 | 980.70 | 51.675 | 205.926 | 27.22 | 338.03 |
| workers-2-8 | 4970.70 | 994.47 | 50.578 | 200.563 | 38.47 | 412.91 |
| workers-4-9 | 4971.90 | 995.81 | 50.400 | 200.477 | 46.13 | 818.48 |
| native-1 | 4933.45 | 990.32 | 57.006 | 204.927 | 15.47 | 277.45 |

1/2/4 worker 吞吐中位数分别为 **4931.15 / 4970.70 / 4979.40 req/s**。四 worker 比一 worker 仅高 **0.98%**，CPU中位数从27.37增至39.68秒，RSS中位数从321.44增至818.48 MiB。九轮无请求错误。HTTP在途不是Metrics的正式压力指标；本组没有正式资格声明。

### 外部工具：固定直连后的三对交替

| 轮次 | req/s | HTTP平均在途 | HTTP P99 ms | CPU s | RSS MiB | 失败请求 |
|---|---:|---:|---:|---:|---:|---:|
| direct-locust-1 | 4954.90 | 997.85 | 210 | 16.11 | 106.78 | 0 |
| direct-jmeter-2 | 4945.30 | 995.38 | 224 | 15.34 | 1026.09 | 0 |
| direct-jmeter-3 | 4972.45 | 999.55 | 208 | 15.50 | 1000.86 | 0 |
| direct-locust-4 | 4954.30 | 997.92 | 210 | 16.08 | 108.16 | 0 |
| direct-locust-5 | 4726.05 | 981.34 | 270 | 15.99 | 107.83 | 0 |
| direct-jmeter-6 | 4952.15 | 997.07 | 223 | 14.62 | 1019.11 | 0 |

Locust/JMeter吞吐中位数为 **4954.30 / 4952.15 req/s**。Locust第三轮4726.05没有隐藏或用更好轮次替换。两者的CPU/RSS与本项目执行组统计范围不同，P99计算和采样边界也不同；这里只证明相同fixture下可达到相近HTTP量级，不给整体工具排名。

### 保留的代理污染轮次

最初JMeter继承本机代理环境，错误记录显示尝试连接 `127.0.0.1:8890`，与fixture端口不同。这三轮属于**环境污染且失败**，不纳入直连中位数。修正仅作用于诊断子进程：显式清除HTTP/HTTPS/SOCKS代理并设置loopback bypass；不修改用户系统代理。窗口记录保存生效的proxy properties，修正后三轮均零错误。

| 原轮次 | req/s | 失败请求 | 判读 |
|---|---:|---:|---|
| locust-1 | 4917.80 | 0 | 成功；配对组重跑，单独保留 |
| jmeter-2 | 4416.05 | 12 | 代理污染、失败 |
| jmeter-3 | 3689.55 | 141 | 代理污染、失败 |
| locust-4 | 4809.95 | 0 | 成功；配对组重跑，单独保留 |
| locust-5 | 4919.20 | 0 | 成功；配对组重跑，单独保留 |
| jmeter-6 | 3970.00 | 38 | 代理污染、失败 |

### 完整结果路径的侵入式归因

单轮诊断：2268.10 req/s，正式 actual_pressure=580.713/1000，资格仍为 `indeterminate`，原因是压力不足。HTTP平均在途454.544与正式压力不是同一个口径，不能相互代替。57697个成功Turn全部提交，Metrics提交/消费637669条，Saver提交/写入234628条；队列峰值7546/4714，清理无残留。

| 响应完成到下一发送的分段 | 测量期样本均值 ms |
|---|---:|
| 原生完成→runtime返回 | 56.006 |
| runtime返回→名额释放 | 0.007 |
| 名额释放→下一prepare开始 | 107.242 |
| 下一prepare | 11.373 |
| prepare完成→实际发送 | 66.672 |
| **总计** | **241.299** |

352条测量期完整trace中，结果余量等待均值 **166.422 ms**，约占上述总时间 **69.0%**；它横跨分段，不能再与分段相加。所有样本的余量等待不超过对应补发总间隔。全阶段完整trace429条、尾部不完整8条、溢出0条。

Metrics batch墙钟/线程CPU合计10.35/4.51秒，Saver为21.13/8.06秒。SQL、事务、内部flush等计时可能嵌套，不能简单相加，也不能把墙钟减CPU直接当作GIL等待。样本中的名额释放很短，当前主要问题是等待可用结果容量以及并行处理的调度成本。

全运行含预热及收尾，平均约11.05条Metrics入口记录、4.07条Saver记录/成功Turn。这是当前诊断计数比值，不是固定每请求公式；容量规划应按事实种类及负载重新核算，不能只按一个请求等于一行SQL估算。

### 完整链路：线程与诊断结果 owner，固定最大批次100

AB、BA、AB，容量均8192，无checkpoint/cache覆盖。子进程CPU/RSS按父子总量报告；本节RSS统一采用测量窗口内100ms采样值，区别于父进程全生命周期高水位。六轮请求错误均为0、成功Turn与最终提交数相等，但资格均为 `indeterminate`。进程原型始终 `formal_result_claim=false`。

| 轮次 | req/s | 正式actual_pressure | TTFT/E2E P99 ms | CPU s | RSS MiB | 队列 Metrics/Saver | 成功=提交 Turn |
|---|---:|---:|---|---:|---:|---|---:|
| result-threads-1 | 2609.15 | 637.12 | 54.775/206.514 | 25.99 | 402.36 | 7356/4096 | 66053 |
| result-process-2 | 2780.85 | 629.22 | 53.147/204.871 | 30.66 | 497.06 | 6056/957 | 70767 |
| result-process-3 | 2514.95 | 579.65 | 58.684/225.190 | 30.06 | 465.09 | 5864/931 | 63920 |
| result-threads-4 | 2624.25 | 640.63 | 53.644/206.449 | 26.39 | 390.36 | 7624/3920 | 66767 |
| result-threads-5 | 2337.65 | 603.26 | 54.736/206.694 | 26.05 | 418.17 | 7710/4355 | 61238 |
| result-process-6 | 2069.00 | 523.99 | 52.310/211.905 | 30.60 | 463.61 | 6465/988 | 53900 |

线程/进程吞吐中位数 **2609.15 / 2514.95 req/s**，进程低约 **3.61%**；正式压力中位数 **637.12 / 579.65**，均远低于950下界。本组不支持把当前原型直接换成正式结果进程。线程压力距950仍差312.88，需要约49.11%的相对提升；工程参考4750 req/s距当前中位数仍差2140.85，约82.05%。吞吐参考不替代正式资格。

一个已经定位的结构性问题：诊断原型在每个输入IPC frame末尾执行 `flush_facts()`、写出不足100条的pending结果并发送提交ack。输入100条混合事实通常只产生约36–38条持久化记录，因而实际SQLite事务远小于配置上限。三轮记录/事务分别为286762/7908、259599/7037、219444/5831，即36.26/36.89/37.63条/事务。它不是与生产Saver实际组批完全相同的隔离实验，不能将差异全部归因于进程开销或GIL。

**据此收敛实现方向：**先把消费水位与提交水位分离，输出按ResultRecord组批；保持已消费、等待提交和IPC在途全部计入可靠容量，flush显式等待提交。HTTP补发只等待必要的可用容量，不能强制逐输入frame提交。完成这个最小闭环后再比较同条件线程/进程，结果进程是否进入产品仍须以完整负载达标为门槛。SQLite独立写入是否需要更换，继续由完整schema容量实验决定。

本轮没有修改上述生产交接协议，也没有把失败的进程原型升级为正式后端。该实现与故障验收仍是未完成工作。

## 验证与交付状态

- `uv lock --check` 通过。
- 本轮全量 `uv run pytest`：1238 passed / 47 skipped。随后补充诊断测试及JMeter直连修正；最终对全部相关基准入口重跑：**56 passed / 1 skipped**，80.50秒。跳过项是显式机器性能guardrail；本轮容量数据由以上独占CLI实验提供，不声称该guardrail通过。
- 最终 Ruff 与 `git diff --check` 通过，无项目测试warning。JMeter自身的deprecated plugin/X11提示保留在工具日志中。
- 未修改生产Executor或Rust；本轮不把历史覆盖率/Cargo结果称作重新执行。
- 29轮容量/诊断命令全部保留，含3轮代理污染失败；没有通过增加队列、删掉事实、放宽资格或隐藏慢轮来宣称成功。
- 尚未完成：生产结果交接架构改造、C1000/4短测正式达标、控制组回归、120秒/10分钟长测、Observation/查询配对及新架构故障验收。真实模型服务验收不在本轮范围。
- 未 commit 或 push。

完整原始数据归档：[execution-topology-2026-09-29.json.gz](../benchmarks/reports/execution-topology-2026-09-29.json.gz)。
包含29轮命令/退出码、逐请求JTL与资源采样、JSON结果、stderr、诊断trace、旧/新基准源码快照及验证日志；不包含可重建的fixture二进制、临时JDK或工具安装包。归档内每个文本文件含SHA256；`source-snapshot.json`是第一次测量前源码，`final_source_snapshot`保留直连修正后源码，不能混称同一源文件版本。
