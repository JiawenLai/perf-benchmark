# Alloy 四信号平台与 Observer 优化验证

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

本轮以 `3bd1eaa82aa2ab0a8c474615ab5a49322885c8af` 为生产源码基线。实现 Alloy 替换 Collector，补齐 Prometheus、Tempo、Loki、Pyroscope 和 Grafana 的本地持久化部署；推理引擎本轮只预留 `/metrics`，不接服务端 Span。

## 实现与测量边界

- ResultReader 在同一 SQLite 快照内按表批量查询，并在 JSON 解码与冻结前关闭读事务。页内顺序、版本、游标和 high watermark 契约保持不变；正式 schema 与指标定义没有改变。
- Trace 队列使用普通/优先两条 deque，共用含 in-flight 的数量和估计字节预算；取批按 3:1 公平调度。去除预先完整 JSON 编码和额外三次重试，短重试由 OTLP SDK、下游重试由 Alloy 管理。
- 未 head-sample 的慢请求概要默认每秒最多 20 Span，主动采样计数与网络/过载丢弃分开。错误、重试和 head-selected 概要仍受总队列容量限制。
- Observer 从外部采样 Python host、子进程（包含 Go executor）和 Observer，按同一次采样合计 benchmark_total；CPU 100% 表示一核，RSS 合计可能重复计算共享页。没有向 Go 收流路径增加采样工作。
- Alloy 采集指标并 remote_write，接收 OTLP Trace/日志，采集本 Compose 项目容器日志与可选 Benchmark 日志；Profile 默认使用 Alloy 自身真实 pprof。
- 三个 Grafana 看板分别展示 Benchmark、推理引擎原生指标和四信号平台。空目标保持无数据，不用假目标或零值冒充真实服务。

## 功能验证

| 验证 | 结果 |
| --- | --- |
| `uv lock --check` | 通过 |
| `uv run --extra observation pytest -q` | 558 passed，13 skipped，234.48 s，无 warning |
| 真实 Ollama `tests/e2e/test_openqa.py -m real_e2e` | 2 passed，2 deselected，77.47 s；流式 30 请求、非流式 10 请求 |
| 显式平台 `test_e2e.py` + `test_stack.py` | 4 passed，50.91 s；客户端 Trace/重试/取消、运行中指标、引擎 metrics fixture、日志/Profile |
| 最终 `test_stack.py` + `test_examples.py` 复验 | 3 passed，13.27 s |
| 性能测量后恢复平台，重跑 `test_stack.py` | 2 passed，10.26 s |
| Ruff / Pyrefly | 通过，Pyrefly 0 diagnostics |
| 核心代码规模 | 8917 物理行，低于 9000 门槛 |

SQLite 批量查询测试覆盖 1200 条记录与 999 个绑定参数上限，查询数少于 20，读取阶段没有逐记录 `PRAGMA table_info`。已有事务回滚、跨库游标、幂等和短页 checkpoint 行为测试继续通过。

实际启动六个服务后，Alloy 配置校验通过；Grafana 的四个 datasource 与三个 dashboard 均可读取，五个后端/采集器 scrape 目标均为 up=1。Pyroscope 经 Grafana datasource 查询返回非空 CPU Profile。

另运行 `examples/observation/ollama.yaml` 的两个真实请求，Run 为 `run-4e928f5fd10e`。两个客户端 Trace 均在 Tempo 查询成功，异步 stderr 日志经 Alloy 进入 Loki。此例用于功能闭环，不作为吞吐验收。

vLLM/SGLang 没有真实服务，测试只临时注入标有 `integration-fixture` 的 `/metrics` 端点，验证热更新发现、原始名字与 labels 保留；测试结束恢复空目标。没有验证真实引擎指标、服务端 Span、GPU 或推理引擎 Profile。

## 性能对照

**历史性能验收未通过；后续确认存在参考服务污染，见 [归因与修复](observation-ttft-2026-09-06.md)。** 原始正式矩阵已完成 90 次，18 项三方配对比较中 12 passed、4 inconclusive、2 regression。执行跨 2026-09-05/06，本机为 macOS 26.6.2 arm64、10 CPU、Python 3.12.9。命令：

```bash
uv run --extra observation python benchmarks/observation.py \
  --baseline /tmp/perf-observation-baseline.LXbu86 \
  --output /tmp/observation-alloy-3bd1eaa.json
```

固定 native-go full 路径；C32/256/1000，64/256 个输出事件，每秒 20 事件，预热 5 s、测量 20 s。每种负载进行改动前关闭观测、改动后关闭观测、改动后开启观测三种配置，各五轮、交替顺序，共 90 次。保留全部单轮与 bootstrap 配对区间；吞吐下降 ≤1%、TTFT/E2E P99 增幅 ≤2%，事件循环 P99 ≤10 ms，另保留错误、占用和 server write 检查。

性能测量期间暂停本轮六个观测容器，不并行执行测试、构建或下载。该矩阵的 OTLP 接收端与 Python 推理参考服务处于同一进程，未实现二者隔离；后续归因发现参考服务 GC 会污染比较，见 [TTFT 夹具修复](observation-ttft-2026-09-06.md)。矩阵不包含六个实际后端的同机 CPU/磁盘竞争。真实 Alloy 四信号链路另由上述集成测试验证，二者不能互相替代。

### 正式矩阵结果

下表为当前版本开启观测相对关闭观测，百分比为五轮配对变化中位数，方括号为 TTFT 配对 bootstrap 95% 区间。

| 并发 | 输出事件数 | 吞吐变化 | TTFT P99 变化及区间 | E2E P99 变化 | 判定 |
| --- | --- | --- | --- | --- | --- |
| 32 | 64 | +0.000% | -0.261% [-1.040%, +0.290%] | -0.001% | passed |
| 32 | 256 | +0.000% | +0.303% [-0.611%, +2.131%] | +0.006% | inconclusive |
| 256 | 64 | +0.000% | +0.587% [-0.789%, +1.268%] | +0.007% | passed |
| 256 | 256 | +0.000% | +0.009% [-0.881%, +0.363%] | +0.001% | passed |
| 1000 | 64 | +0.000% | +26.119% [+5.542%, +29.735%] | +0.474% | regression |
| 1000 | 256 | +0.000% | +0.140% [-1.616%, +4.830%] | +0.001% | inconclusive |

90/90 次均通过单轮硬检查：无请求/准确性/writer 错误、无 Observation degraded，事件循环 P99 最高 4.544 ms。所有负载的吞吐配对变化为 0%，E2E P99 均满足 2% 门槛；这不抵消 TTFT 失败。

C1000/64 下，当前 on 相对改动前 off 的 TTFT P99 中位增幅也达到 20.598%，区间 [11.801%, 29.501%]。三方矩阵的基线是旧版本关闭观测，因此只能确认当前开启观测的开销，不足以单独归因于本次改动。下面的有限诊断补充旧版本开启观测和 Observer 调度优先级对照。

原始全部轮次、资源快照和配对区间保存在 [压缩报告](../benchmarks/reports/observation-alloy-3bd1eaa.json.gz)。报告 SHA-256：`70559be5b96f524f4082d943178609d3047afc7591de5f8424e1d4a2d217c659`。不删除较慢轮次，不放宽验收门槛，不把 inconclusive 当作通过。

### 有限诊断

随后保持 C1000/64 和相同测量时长，交替运行三轮 off、旧版本 on、当前 on，以及仅对 Observer 执行 `os.nice(10)` 的临时副本。此处是定位实验，不是五轮性能验收，不覆盖或取代原始失败。

| 诊断配置 | 三轮 TTFT P99（ms） | 中位值（ms） |
| --- | --- | --- |
| off | 55.243 / 64.121 / 55.938 | 55.938 |
| old_on | 66.859 / 69.625 / 65.138 | 66.859 |
| on | 69.953 / 69.245 / 71.921 | 69.953 |
| nice_on | 67.742 / 66.089 / 69.941 | 67.742 |

旧版本开启观测也有明显开销，说明问题并非本次改动才出现；但三轮结果不足以证明本次改动没有额外影响，具体 CPU/调度/读取归因仍未完成。降低优先级没有稳定消除回退，因此没有将 nice 改动写入生产代码，也没有以牺牲实时观察或删减正式事实绕过门槛。

[诊断原始记录](../benchmarks/reports/observation-alloy-diagnosis.json.gz)保留全部 12 次结果。当时未解决的是 C1000 短输出 TTFT 差异的归因，以及部分场景配对区间不收敛；后续定位见上述修复报告。平台功能已验证，不能宣称观测无干扰或性能已验收。

## 使用

[部署与接入说明](../examples/observation/README.md)列出启动命令、Ollama 示例、引擎目标 JSON、日志与 Profile 接口。SQLite 继续作为每次 Run 的唯一权威结果；后端数据是可丢失、可重建的诊断视图。
