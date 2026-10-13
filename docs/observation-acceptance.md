# 合入 master 后的 Observation 性能验收

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

本轮是独立验收，不能用此前 6 秒短窗口数据代替。**结论：性能验收未通过。**
有效负载中存在超过预算的 P99 TTFT 回归，高并发还存在明确的队列过载。

## 2026-09-05 后续定位与修复

本节覆盖下文对“当前候选实现”的描述；下文原始结果仍保留为合入时的历史证据。
修复后整体性能验收仍未通过，但原来的两个主要症状已经被区分：

- Metrics 与 Saver 改为各自由单 owner thread 直接消费 8192 有界队列，已接收事实继续按
  exactly-once 队列记账排空；过载或 backend 故障仍使 Run 失败。
- Standard Metrics 将 DuckDB 临时行按类型有界合并，Trial finalize 前强制写入；没有改变
  `standard-window-v4` 公式、窗口、单位或 unavailable 语义。
- SQLite 保持每批一个事务和最多 100 条记录，但同类记录使用 multi-row INSERT，诊断中
  Saver 单批 CPU P99 从约 18.9ms 降至 9.2ms。
- cyclic GC 只在 Executor runtime 已准备完成到关闭的测量窗口内暂停，并按原状态恢复；
  请求计时仍只使用已有单调时间事实。
- Observer 不再把“Prometheus 端口已监听”报告为 ready；至少完成一次增量读取并追平可见
  sequence 后才向 Host 报告 ready。
- 性能 harness 将吞吐 cohort 与延迟 cohort 分开：吞吐仍按窗口内完成计数，TTFT/E2E
  改为按窗口内开始的请求取样。baseline/off/on 统一运行当前 harness，仅通过
  `PYTHONPATH` 切换被测生产源码。

最终 C=256 / 256 事件使用 5 组成对、5 秒预热和 20 秒测量，15 次运行全部通过基础 guard：

| 对照 | 吞吐中位变化 | P99 TTFT 中位变化 | P99 E2E 中位变化 | 判断 |
| --- | ---: | ---: | ---: | --- |
| baseline → off | 0.00% | −6.52% | −0.013% | 本比较通过 |
| baseline → on | 0.00% | −9.38% | +0.00008% | inconclusive |
| off → on | 0.00% | −3.10% | +0.0031% | inconclusive |

后两项的 TTFT bootstrap 区间仍跨越 +2% 门槛，因此不能宣称 Observation 开销验收通过；
但合入时 `off → on` 的确定性 +15.71% 回归未复现。没有删除单轮或放宽阈值。

C=1000 / 64 事件的 baseline 仍在预热期发生 Metrics overload，不能作为有效相对基线。
修复后的 off/on 单轮均完成 8000/8000 请求，Metrics/Saver 无过载，Observation 开启时
Observer 未 degraded；吞吐为 300 requests/s，目标在途比例约 96%。但是 full 路径的
event-loop lag P99 仍约 14.8–18.1ms，高于 10ms 硬门槛。显式全场景 guardrail 的
15 次运行也因 full 路径 16ms 左右的 lag 失败，raw 与 single/multi 明显更低。
因此结论是“高并发容量故障已修复，但尾部调度延迟尚未达标”，不是 passed。

功能与静态验证：`uv lock --check`、Ruff、compileall、核心 8000 行检查通过；全量测试为
523 passed、11 skipped。真实 vLLM 服务端 Trace 和专用隔离机上的统计收敛仍未验证。

## 2026-09-05 结果快照与编码优化复验

本轮基于 `2d7af7b8167c527c985be117d33ad1772d4bd53d`，在主工作区继续修改。
Saver 对不可变标量直接复用，缓存 dataclass 字段名，仍递归复制所有嵌套容器；SQLite 将
校验和 JSON 展开合为一次遍历，继续使用 orjson 和每批 multi-row INSERT 事务。
队列容量 8192、默认批量 100、记录身份及测量合同均未改变。

新增嵌套 MeasurementRecord 用例还复现了原实现提前编码 JSON、绕过凭据和非有限数值校验的
缺口。本轮统一在编码前校验；非法值使 writer 失败，已提交的 Trial 仍可读取。

使用相同 harness、C1000、64 事件、20 events/s、5 秒预热、20 秒测量、各三轮：

| 实现 | 三轮 loop-lag P99（ms） | 中位数（ms） | 判断 |
| --- | --- | ---: | --- |
| 修改前 | 21.02 / 16.31 / 16.81 | 16.81 | 未通过 |
| 保留的快照与编码优化 | 12.07 / 11.68 / 16.58 | 12.07 | 未通过 |
| 实验：批量 32（未保留） | 11.26 / 14.45 / 11.11 | 11.26 | 未通过 |
| 实验：批次间 sleep(0)（未保留） | 10.22 / 13.87 / 10.87 | 10.87 | 未通过 |
| 保留实现 + Observation | 20.10 / 11.42 / 12.81 | 12.81 | 未通过 |

15 轮均完成 8000/8000 请求，吞吐均为 300 requests/s。保留实现的 loop-lag P99 中位数
下降约 28.2%，但三轮均超过 10ms，不能宣称整体性能验收通过。本轮是顺序执行的前后对照，
不是新的五轮配对置信区间验收；此前 C256 的 inconclusive 结论仍未被替代。
两个批处理实验都未稳定达标，未修改生产批量或加入主动休眠。
Observation 开启三轮 Metrics/Saver 均无错误、Observer 均未 degraded；开启组没有本轮修改前
的配对基线，因此不把 off/on 的非配对结果解释为 Observation 相对开销。
本轮未重跑原有五路径 × 三轮 guardrail；上述 full 路径三轮已明确未通过相同 10ms 门槛。

代表性含 10 个指标的 Turn 记录微测量（1000 次、三轮最佳值，仅用于定位）：快照构造
25.9 → 11.5 μs/record，编码 48.1 → 26.9 μs/record；不以微测量代替端到端验收。

[全部 15 轮原始数据](../benchmarks/reports/result-path-optimization-2d7af7b.json.gz)
包含吞吐、延迟、队列峰值、writer 错误、源端统计和环境。
复现保留实现：

```bash
uv run python benchmarks/client_saturation.py --scenario full --concurrency 1000 \
  --repetitions 3 --warmup 5 --duration 20 --chunks 64 --rate 20 --json
```

本轮最终验证：

- `uv lock --check`、Ruff、compileall、核心 8000 行门槛通过。
- `uv run --extra observation pytest -q`：528 passed、11 skipped，无 warning。
  跳过项仍包括显式启用的真实服务/数据集与完整五路径性能测试。
- 对本轮 off/on 六轮原始结果执行相同 10ms 断言，六轮全部失败；请求数量、目标在途比例
  ≥95% 和 writer 无错误检查通过。
- `uv run --extra observation pyrefly check perf_benchmark --output-format json`：
  **189 errors、6 warnings，未通过**。同一工具对 `2d7af7b` 的检查也为 189 errors、6 warnings；
  按文件、类别、诊断内容和严重性比较，新增/消除诊断均为 0（忽略编辑造成的行号偏移）。
  使用既有 `pyrightconfig.json` 环境设置，未新增 ignore 或降级检查。
  这次是生产源码检查，不宣称测试与 benchmark 脚本已通过类型检查。

## 固定版本与方法

- 重构前基线：`0c31a332131973d4ed02aab52969a3c8f4ac0330`。
- 已提交并 fast-forward 合入 master：`34e81ceff434bb4d2f00d08bc8bcddf7f98968b1`。
- 两个版本分别从 Git archive 提取；候选版本的生产代码在本轮测量中不修改。
- 统一使用同一 Python/依赖环境，每轮独立 source/client 进程，显式设置对应的 PYTHONPATH。
- 三个变体：baseline、候选关闭 Observation、候选默认开启 Observation。
- C=32/256/1000 × 64/256 输出事件 × 5 轮 × 3 个变体，共 90 轮；交替执行顺序。
- 预热 5 秒、测量 20 秒、每请求 20 个输出事件/秒，4096-byte fixture。
- 256 事件持续约 12.8 秒，超过默认 10 秒慢请求阈值，因而会额外保留客户端概要 Trace。
- 不在性能测试期间并行运行 pytest、构建或其他主动压测；不擅自停止用户现有应用/容器。
- 环境：macOS 26.6.2 arm64、Python 3.12.9、10 CPU；aiohttp 3.14.1、orjson 3.12.0、uvloop 0.22.1。
- 已核对每个 C/输出长度场景内，三组五轮请求正文 fingerprint 一致。

本机仍有桌面应用、WindowServer 和 Docker 虚拟机等后台活动，不属于专用隔离验收机。
这项限制不是放宽门槛的理由，也不能在没有证据时把回归归因于环境。

## 判定规则

- 保留吞吐下降 ≤1%、P99 TTFT/E2E 增幅 ≤2% 以及原有 event-loop lag 等硬门槛。
- 成对相对变化使用中位数；保留每轮原始值，并报告固定种子 bootstrap 区间。
- 基线自身过载或未满足门槛时，该场景的相对开销不能作为通过证据。
- 噪声区间跨越阈值时标记 inconclusive；明确失败和不确定都不能宣称整体验收通过。
- 接收端输出事件不等于模型 token；本轮不代表真实 vLLM tracing 开销。

## 结果

90 轮全部执行完毕。C=32/256 的 60 轮均通过基础门槛；C=1000 的 30 轮均因
Metrics 队列过载而失效。基础门槛通过不代表相对开销在预算内。

### 有效场景的配对中位变化

下表每项有 5 对数据；正数表示变大。吞吐的中位相对变化均为 0%，不能仅据此判断尾延迟。
`on` 为默认 Observation，`off` 为同一候选提交关闭 Observation。

| C / 事件数 | 对照 | P99 TTFT | P99 E2E | 判断 |
| --- | --- | ---: | ---: | --- |
| 32 / 64 | baseline → off | +0.80% | +0.03% | inconclusive |
| 32 / 64 | baseline → on | +1.30% | +0.03% | inconclusive |
| 32 / 64 | off → on | +1.64% | −0.003% | inconclusive |
| 32 / 256 | baseline → off | −2.28% | −0.007% | 本比较通过 |
| 32 / 256 | baseline → on | −2.50% | +0.009% | 本比较通过 |
| 32 / 256 | off → on | +0.55% | +0.009% | inconclusive |
| 256 / 64 | baseline → off | +7.60% | −0.03% | inconclusive |
| 256 / 64 | baseline → on | +2.30% | −0.02% | inconclusive |
| 256 / 64 | off → on | −4.65% | +0.02% | inconclusive |
| 256 / 256 | baseline → off | +3.78% | +0.12% | inconclusive |
| 256 / 256 | baseline → on | **+22.96%** | +0.12% | **regression** |
| 256 / 256 | off → on | **+15.71%** | +0.06% | **regression** |

C=256 / 256 事件中，on/off 的五轮 P99 TTFT 增幅均超过 +2%；
配对中位数的 bootstrap 95% 区间为 **[+2.12%, +57.62%]**。
on/baseline 的对应区间为 **[+4.38%, +57.38%]**。这两项不能只归为噪声。
其他 inconclusive 项的区间跨越门槛；没有删去异常轮次或放宽门槛。

长输出场景中，每轮 C=256 的完成请求样本数为 256。现有 harness 按完成时间选择 cohort，
所以这批请求的 TTFT 可以发生在预热期；不能声称这是纯稳态 TTFT，也不能直接把回归
归因于稍后发生的 Trace 批量导出。确认热点需另行最小化/剖析，不在本轮修改生产实现。

### C=1000：核心过载与诊断丢弃分别报告

- 两种输出长度、三组代码、五轮中均出现 `BatchWriterOverloaded`。
- `writer_errors.metrics` 报队列满；Saver 未报告故障。
- 64 事件首轮三组均已提交 1000 个成功请求，随后取消未完成的请求。
  故障发生在预热期间，正式窗口的吞吐/在途数为零。此时低 lag、零队列峰值是空闲期
  采样结果，不是性能改善，也不表示队列从未满过。
- 256 事件开启组的 overload Trace 丢弃数依次为 **138、140、0、139、138**，
  其中四轮 observation degraded。没有网络导出失败。这是单独的诊断数据损失，
  不能用旧基线也过载来掩盖；同样不能用失效的核心负载证明其正常容量。
- 请求结果已提交部分保留，Trace 可从 SQLite 补导；不承诺丢弃的未提交核心事实可恢复。

### 原有分层 guardrail

在固定候选源码上单独运行原有 opt-in 测试，5 条路径 × 3 轮，共 15 轮，
pytest 结果为 **1 failed，407.63 秒**。不是用常规功能测试代替性能门槛。

| 路径 | 第 1/2/3 轮 event-loop lag P99（ms） | 已发现的问题 |
| --- | --- | --- |
| raw | 4.83 / 7.35 / 7.70 | 未超过 10 ms lag 门槛 |
| single | 8.33 / 15.59 / 8.26 | 第 2 轮 lag 超限 |
| multi | 22.63 / 12.12 / 17.63 | 三轮 lag 超限 |
| full | 1.26 / 1.38 / 1.35 | 三轮 Metrics 过载，窗口已无有效负载，lag 无验收意义 |
| hook | 21.30 / 14.91 / 13.29 | 三轮 lag 超限 |

测试在子进程非零退出断言处失败，后续断言未执行；表中 lag 超限是对其完整记录的独立核对，
不声称 pytest 逐项执行了所有断言。非 full 路径的目标事件速率比例为 96.79%–98.50%，
但达到事件速率不代表满足 lag 门槛。该测试没有 Observation 三组对照，不能据此归因于 Observation。

### 主进程资源

以下为五轮中位数，每格依次为 baseline / off / on；CPU 为测量窗口使用的平均核数，
RSS 为各轮生命周期高水位，不是窗口平均值。

| C / 事件数 | CPU 核数 | RSS 高水位（MiB） |
| --- | --- | --- |
| 32 / 64 | 0.105 / 0.100 / 0.105 | 169.7 / 177.5 / 168.1 |
| 32 / 256 | 0.070 / 0.076 / 0.075 | 169.2 / 168.4 / 169.1 |
| 256 / 64 | 0.331 / 0.349 / 0.352 | 197.6 / 201.3 / 199.2 |
| 256 / 256 | 0.255 / 0.246 / 0.221 | 220.9 / 209.4 / 205.6 |

CPU 平均值下降不能反证尾延迟回归。原始数据保留 Observer 收尾时 CPU/RSS、积压和丢弃快照，
它不是完整历史，也不是严格测量窗口平均值；本轮没有用该快照推导资源开销曲线。

### 原始数据与复现

- [90 轮三组对照及全部配对统计](../benchmarks/reports/observation-acceptance-34e81ce.json.gz)
- [原有 guardrail 的 JUnit、失败栈与全部 15 轮记录](../benchmarks/reports/observation-guardrail-34e81ce.xml.gz)

两个报告是开发验收工件，不是新增的生产 Run 结果格式。使用上述两个提交的独立源码快照，
在候选源码目录、同一个已安装 observation extra 的环境中运行：

```bash
python benchmarks/observation.py \
  --baseline /absolute/path/to/baseline-source \
  --output /tmp/observation-acceptance.json \
  --concurrency 32 256 1000 --chunks 64 256 --rounds 5 \
  --warmup 5 --duration 20 --rate 20

PERF_BENCHMARK_PERFORMANCE_GUARDRAILS=1 \
PYTHONPATH=/absolute/path/to/candidate-source \
python -m pytest -q \
  tests/performance/test_client_saturation.py::test_client_does_not_pollute_server_measurements \
  --junitxml=/tmp/observation-guardrail.xml -o junit_logging=all
```

### 验收边界

请求完成到观测更新的 P95、Observer 故障下的多轮性能矩阵、真实 vLLM 服务端开关对照
尚未由本轮常规矩阵验证。当前已有明确失败，不能将这些未覆盖项默认为通过。
本轮只提交既有实现并做验收/只读定位，没有扩容 8192 队列、改变采样率、公式或门槛，
也没有实施性能修复。

下一步应分别定位 Metrics 事实入队突发与每批处理耗时、C=256 长输出初始请求波次的 TTFT
热点，以及慢请求概要 Trace 的消费能力；独立验证假设后再修改。当前只确认症状与范围，
尚未证实具体热点，不把扩大队列或改变样本选择当作解决方案。
