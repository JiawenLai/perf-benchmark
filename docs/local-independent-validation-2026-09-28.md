# 无模型服务条件下的本地验证

日期：2026-09-28；基线代码 `1f23f4eb`；macOS arm64、Python 3.12.9、Go 1.26.6。
以下均为本地 Go HTTP fixture 和客户端验证，不代表 vLLM/SGLang 真实性能。

后续诊断、代码改动与交替复测见 [短输出容量跟进](client-capacity-followup-2026-09-28.md)。下文保留首批实现的历史结果。

## C1000 短输出容量复现

```bash
uv run python benchmarks/client_saturation.py --scenario full --concurrency 1000 --duration 20 --warmup 5 --chunks 4 --repetitions 3 --json
uv run python benchmarks/client_saturation.py --scenario full --concurrency 1000 --duration 20 --warmup 5 --chunks 64 --repetitions 3 --json
```

- 4 chunks：3/3 轮发生 `BatchWriterOverloaded`，不报告成功容量或 P99；首轮 Metrics 队列峰值 8192、Saver 6539，另两轮预热期间即失败，其中一轮 Metrics/Saver 均报告过载。历史记录中的单纯 Saver 瓶颈不能直接归因于当前版本。
- 64 chunks：3/3 轮成功、0 writer error；平均在途并发 979.8–987.0；Metrics 队列峰值 2181–3296，Saver 1491–1800；每轮均为 300 requests/s。TTFT/E2E P99 和客户端资源值受本地环境影响，仅作为本次对照记录。
- `--profile` 诊断轮同样过载：Metrics 与 Saver 的 100 记录批次 P99 墙钟分别约 38.6 ms 与 61.2 ms；Metrics 共接受约 99,706 条事实，Saver 约 36,173 条结果，清理后都已消费。队列是在突发生产期间触顶，不能仅用最终累计数说明稳态能力。诊断包装会增加额外开销，不参与正式性能判定。

因此短输出写入优化须继续定位 Metrics 消费、DuckDB 批写和结果转交的相对耗时；本轮没有放宽 8192 容量、丢弃事实或宣称容量问题已修复。

将 Metrics 内部 DuckDB 待写阈值从 turns/attempts/sessions 1000、occupancy 4000 临时提高一倍后，
一次受测试进程干扰的三轮为 2/3 失败；随后独占复测三轮为 **3/3 失败**，均在预热期间发生
Metrics 队列过载。该改动已撤回，不作为性能修复交付。

进一步的诊断轮把 Metrics 处理拆为 `consume`、`_flush_pending`、`timeline.emit`、按表 `_append`。
一次过载轮中批次 P99 约 37 ms，`_flush_pending` 约 36 ms，`timeline.emit` 约 2 μs；
另一轮在同场景成功，但 occupancy Arrow→DuckDB 追加 40 次的中位数约 1.0 ms、
最大值约 777 ms。该长尾不足以证明单一稳定根因，诊断包装本身也会扰动调度；因此没有据此
更改指标公式、occupancy 事实数量或 DuckDB 写入路径。短输出容量问题仍未解决。

## Observation 配对

```bash
uv run python benchmarks/observation.py --dashboard --concurrency 32 --chunks 64 --rounds 5 --duration 5 --warmup 1 --output /tmp/perf-observation-paired-20260928.json
```

五轮 none/basic/dashboard 交替测试共 15 次，所有轮次的既有 guard 均通过。相对 none，basic 的配对吞吐变化中位数 0%、TTFT P99 -0.34%、E2E P99 -0.08%；dashboard 分别为 0%、+0.12%、-0.07%。这些数字只适用于 C32/64 chunks/5 秒本地 fixture，不能外推到 C1000、短输出或真实服务端 Trace。

## 离线准备

`uv run perf-benchmark dataset inspect examples/dataset-inspect.yaml` 已用仓内样本执行，输出字段类型、空值与候选列，不包含请求正文。对带 Normalization/Selector 的本地 Run YAML，可额外输出选前/选后 Session/Turn 数量及长度、时间分布；这仍在 Run 外完成。

本轮对一般本地文件在 Run 启动前计算 SHA-256，固定 Hub commit revision 可作为来源身份；
未固定的 Hub revision、远端 data_files、其他 Loader 和含未知 load_kwargs 的来源仍标为未知。
哈希没有锁定或复制源文件，因此运行中外部修改文件的场景尚未得到跨读取阶段的一致性保证。
TypeSafe 字段选择仅保留为离线候选评估方向：当前没有标注映射样本和服务凭据，未接入或声称评估模型效果。

## 回归

- `uv lock --check`、改动文件的 `uv run ruff check` 与 `git diff --check` 通过。
- `uv run pytest -q`：**1164 passed、47 skipped**，无失败；跳过项包括需显式环境的真实服务、官方 Trace 样本、Alloy 栈及性能门槛。
- 核心代码规模 **9883 行**，低于 10000 行硬门槛；新增 `corpus/inspect.py` 按 Run 外离线工具职责登记为 corpus。
