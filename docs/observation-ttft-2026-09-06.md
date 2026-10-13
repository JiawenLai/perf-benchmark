# Observation TTFT：夹具污染归因与验证

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

原 [Alloy 验证](observation-alloy-2026-09-05.md)的 C1000、64 输出事件、五轮配对报告记录了 on/off TTFT P99 中位增加 26.119%。这个实测差异保留，但不能直接归因为生产客户端的计时错误或 Observer 消费开销。

## 归因实验

基于 `c2c3037`，保持每秒 20 输出事件、预热 5 s、测量 20 s，所有诊断改动只放在临时副本。生产计时、公式、持久化和采样均不在这些实验中修改。

1. 不启动 Observer，仅保留请求 TraceContext，仍出现约 72–74 ms 的 TTFT；只读取、不生成派生指标/Span 也仍出现回退。排除“停掉 Span 导出即可解决”。
2. 分别去掉 traceparent Header 和 TraceContext，都没有单独消除回退。没有据此删除请求关联事实或改变采样语义。
3. 使用 Go 标准库 [httptrace](https://pkg.go.dev/net/http/httptrace)在临时版本记录连接获取、请求写出和响应头到达。连接获取与写出 P99 均低于 0.1 ms，7000/8000 请求复用连接；主要差异位于写出到响应头到达之间。
4. 在模拟服务中记录接收、解析和响应头时间，统一使用同机单调时钟。第二轮 off 的服务端处理入口 P99 为 3.597 ms，on 为 22.524 ms；JSON 解析只有数微秒，响应头到达分别为 4.945/24.371 ms。额外延迟已发生在模拟服务进入请求处理函数之前。
5. 记录模拟服务 GC：出现 15.601/18.447 ms 的 generation-2 停顿，另有 10.553 ms 的 generation-1 停顿。仅在模拟服务中暂停 GC，生产客户端完全不改，得到下面结果。

| 模拟服务暂停 GC 的诊断 | 第 1 轮 TTFT P99 | 第 2 轮 TTFT P99 |
| --- | --- | --- |
| Observation off | 51.993 ms | 51.733 ms |
| Observation on | 52.092 ms | 51.957 ms |

这证明原 Python 模拟服务的停顿及其与负载时序的交互会污染 on/off 归因。仅检查服务端平均 write 耗时和输出事件 lag P99，无法识别发生在请求入口前的少数长停顿。暂停 GC 是定位手段，没有进入生产实现或最终夹具。

原 harness 还把 `/v1/traces` 与推理请求放在同一 Python 进程；这违反独立参考服务的隔离要求。它不是上述回退的唯一原因（不启动 Observer 时仍复现），本次同时修正该缺陷。

## 修复

- 用独立 Go 标准 `net/http` 进程实现参考服务，保持请求正文、SSE 内容、每请求事件数、绝对时钟发出节奏、预热/测量窗口和故障行为。夹具不再加载整个 Python 压测模块及其 GC 对象图。
- OTLP 接收使用第二个独立进程，推理服务不提供 `/v1/traces`。二者的 PID 和角色明确保存在报告中。
- 保留普通、拆分 UTF-8、合并事件、非流式、大请求、HTTP/流式失败、断连和取消测试。父进程负责清理两个服务，异常退出使 harness 失败。
- 报告记录生产实现路径、harness SHA-256、参考服务 SHA-256 和 Go 版本。旧报告保留原夹具语义，新旧夹具的绝对延迟不直接比较为生产优化收益。
- 生产请求时间戳、Metrics 公式、数据库 schema、请求事实、Trace 传播和 GC 没有变化。不减掉延迟，不放宽门槛，不减少正式事实。

## 验证

功能验证已完成：`uv lock --check`、559 passed / 13 skipped 的完整测试、2 项真实 Ollama E2E、Pyrefly 和 Ruff 均通过；新增参考进程测试以 Go race detector 构建并验证独立 OTLP、流式响应和进程清理。性能测量后恢复六个观测服务，`tests/observation/test_stack.py` 再次 2 passed。

初始矩阵为六个场景各五轮、每轮 baseline/off/on，合计 90 次。全部运行检查通过；18 组比较中 13 passed、5 inconclusive，无 regression。依照完成前固定的补测规则，C1000/64、C1000/256、C32/256 各增加十轮三种配置，合并原始五轮，共十五轮判断；不删除原始轮次、不只保留补测。合计 180 次运行，最终 18 组配对比较全部 passed，运行检查全部通过。原验收门槛仍为吞吐下降 ≤1%、TTFT/E2E P99 增幅 ≤2%、事件循环 P99 ≤10 ms，并保留错误、占用、writer 与服务端检查。


基线为 `c2c3037` 的独立源码快照，baseline 使用旧生产源码，off/on 使用当前生产源码；这次没有生产文件差异，三种配置统一使用修复后的 harness 和参考服务。原有事件速率 20/s、预热 5 s、测量 20 s、4096 B 正文、native-go transport 不变。先运行：

```bash
uv run --extra observation python benchmarks/observation.py \
  --baseline /path/to/c2c3037-source \
  --output /tmp/observation-ttft-initial.json \
  --concurrency 1000 32 256
```

再对 `(1000,64)`、`(1000,256)`、`(32,256)` 各运行一次相同命令，指定对应的 `--concurrency`、`--chunks` 和 `--rounds 10`，使用不同输出路径。合并时将补测 round 加 5 后，调用同一个 `benchmarks.observation.compare()`；原始初轮和补测比较也保存在报告中。该追加规则是在初轮完成前固定的，报告中的 bootstrap 区间用于既定工程门槛，不解释成跨场景的同时置信保证。

| 并发 | 输出事件 | 配对轮数 | on/off TTFT P99 中位变化 | 95% bootstrap 区间 | on/off E2E P99 中位变化 | 三组比较 |
| --- | --- | --- | --- | --- | --- | --- |
| 32 | 64 | 5 | -0.081% | [-0.488%, +1.155%] | +0.0024% | passed |
| 32 | 256 | 15 | +0.120% | [-0.573%, +0.780%] | +0.0010% | passed |
| 256 | 64 | 5 | -0.127% | [-0.460%, +0.613%] | +0.0011% | passed |
| 256 | 256 | 5 | -0.010% | [-0.268%, +0.282%] | -0.0002% | passed |
| 1000 | 64 | 15 | -0.291% | [-0.708%, +0.479%] | -0.0052% | passed |
| 1000 | 256 | 15 | +0.033% | [-0.058%, +0.123%] | +0.0007% | passed |

全部比较的吞吐中位变化为 0%，所有运行事件循环 P99 ≤4.337 ms；没有失败、取消、准确性错误、decoder overload、writer 故障或 observation degraded，占用和服务端检查均通过。

保留单轮波动：C1000/256 补测第 7 轮（合并 round=12）on/off TTFT P99 为 71.179/50.552 ms，变化 +40.802%。该轮事件循环 P99 为 2.047 ms，服务端输出 lag P99 为 0.212 ms，没有 late event；现有采样不足以定位这次单轮停顿。它未被排除。通过的是既定配对中位数及区间门槛，不代表每轮或每个请求无抖动，不把此孤立样本再次武断归因为 Observer 或服务端 GC。

测量期间暂停六个观测容器，不并行执行测试、构建或下载。矩阵覆盖独立 Observer 和 mock OTLP 接收进程，不覆盖实际 Alloy/Tempo/Loki/Pyroscope 同机运行的全部资源竞争；真实平台链路属于单独功能验证。生产 TTFT 仍记录客户端实际读取首个有效输出的时间，真实服务自身排队/GC/网络延迟应保留，不能为得到较小数值而扣除。

完整 [180 次报告](../benchmarks/reports/observation-ttft-fixed-c2c3037.json.gz)（SHA-256 `da10e9af51823bc3895027308aa6abc8ada34dea50205b6434f89c2ab21715fc`）和 [诊断原始记录](../benchmarks/reports/observation-ttft-diagnosis-c2c3037.json.gz)均保留。新旧夹具的绝对延迟不能当成生产代码优化幅度。
