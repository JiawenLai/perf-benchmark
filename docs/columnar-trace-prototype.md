# 列式 ResponseTrace：隔离原型验证

日期：2026-09-02。比较对象是当前包含持续持久化改造的工作树，不是裸 `6099ebf`。
用户授权范围为跨 Decoder → Metrics 的小原型对照；没有调整 GC 策略或性能门槛。

结论：列式贯通能够显著降低样本的 Python 对象开销，但不能单独保证 P99 稳定达标。
完整守卫的重复运行仍出现超限，因此原型没有应用到生产工作树，不应作为“性能缺口已修复”合入。

## 原型内容

```text
Decoder：三列 array('q')，逐事件追加整数
  → 结束时冻结为只读 bytes-backed Arrow RecordBatch
  → ResponseTrace / Metrics 事实队列保留 RecordBatch
  → Metrics owner thread：按批合并列，生成 ListArray
  → 原有 DuckDB 派生、窗口与 sweep 查询
  → 原有 SQLite 结果写入
```

三列分别是 `event_index: int64`、`received_ns: int64`、`output_chars: int64`。
保留显式事件序号，不把相同时间戳的事件合并。非流式响应仍没有流式输出样本。

这不是全链路零复制：冻结时有一次按列的字节复制，Metrics 批内使用 `concat_arrays` 合并列时
也会复制数据；收益是消除逐事件 Python tuple，以及 Metrics 为每个 Turn 重建的样本 Python 列表。
参见 [Arrow from_buffers](https://arrow.apache.org/docs/python/generated/pyarrow.Array.html#pyarrow.Array.from_buffers)
和 [concat_arrays](https://arrow.apache.org/docs/python/generated/pyarrow.concat_arrays.html)。

协议解析仍在原来的 Decoder 线程；数据库仍由各自 owner thread 独占。没有增加依赖、队列、
并发层、缓存层或通用公式框架，没有修改 SQLite schema、指标公式或窗口语义。

原型仅改动三个生产文件，净增加 18 行：measurement +2、sse +5、standard Metrics runtime +11。
benchmark 仅适配列式计数，维持 `[start_ns, end_ns)` 时间窗口；门槛测试本身没有修改。

## 隔离和重现

生产工作树的文件没有应用原型；以下副本都位于明确标记的临时原型目录：

- 基线：`/tmp/perf-columnar-prototype.DzTIWD/baseline`
- 原型：`/tmp/perf-columnar-prototype.DzTIWD/candidate`
- 对照及原始输出：`/tmp/perf-columnar-prototype.DzTIWD`
- 历史代码变更：[未应用的原型补丁](prototypes/columnar-trace.patch)，在当时的基线上通过了
  `git apply --check`。补丁是实验归档，其中旧文件名不代表当前执行路径；2026-09-03 SSE
  职责拆分后不能直接应用于当前源码，需要重新建立对照实验，不能据此恢复旧解析实现。

没有 commit、push、兼容层或 migration。临时目录可被系统清理，补丁保存在仓库文档目录中。

共用当前工作树虚拟环境中的 CPython 3.12.9、aiohttp 3.14.1、uvloop 0.22.1、DuckDB 1.5.5、
PyArrow 25.0.1。各次运行通过 `PYTHONPATH` 指向自己的代码副本，使用独立客户端和 mock 服务端进程。
负载为 C=1,000、warmup=5 s、duration=20 s、64 chunks/request、20 chunks/s。压测串行执行，
不与普通测试或内存探针并行；第二轮反转 A/B 顺序。

## 指标与行为等价性

- 原型 Executor/Metrics 定向测试：26 passed。
- 原型完整普通回归：161 passed、9 skipped，无 warning；真实模型 E2E 本轮没有启用。
- `uv lock --check`、ruff、compileall 通过。
- 与基线比较 29,648 个指标点、108 个 Turn 结果、6 组 Trial 诊断，一致；浮点 rtol/atol 为 1e-12。
- 差分覆盖缺失 usage、非流式、同时间戳输出、失败/取消、跨窗口完成和失败重复实验。
- 新增行为检查包括超过浮点精确整数范围的纳秒时间戳、只读缓冲区、Decoder 关闭后 Trace 仍有效，
  以及 benchmark 半开区间计数。不通过私有属性或代码形状判断性能。

## 三轮独立 full A/B

开始前，当前工作树的额外复现为 full P99=11.419 ms，超过 10 ms。

| 轮次 | 基线 P99（ms） | 原型 P99（ms） | 基线 chunks/s | 原型 chunks/s |
| --- | ---: | ---: | ---: | ---: |
| 1 | 9.278 | 7.570 | 19,333.30 | 19,371.85 |
| 2 | 14.460 | 9.668 | 19,225.30 | 19,363.10 |
| 3 | 11.659 | 7.767 | 19,271.00 | 19,266.75 |

原型在这一组独立 full 中 3/3 低于 10 ms；基线 1/3。所有运行都在请求仍执行时读到 4,000 条
已提交 Turn，平均 in-flight 为 1,000，队列满采样比例为 0。不能用独立 full 代替完整五场景守卫。

## 三轮完整性能守卫

随后在原型副本内串行执行三次现有的 `tests/performance/test_client_saturation.py`，没有加载
诊断探针。该测试文件与生产工作树逐字节相同，负载和 10 ms 门槛均未调整。每次测试使用独立
进程，内部按 raw、single、multi、full、hook 的现有顺序运行。等价复验入口为：

```bash
PERF_BENCHMARK_PERFORMANCE_GUARDRAILS=1 uv run pytest tests/performance/test_client_saturation.py -q -s
```

本次实际使用共享虚拟环境的 Python，并将 `PYTHONPATH` 与工作目录都指向原型副本。
以下数值均为 event-loop lag P99，单位 ms，不是请求时延或 TTFT/ITL 误差：

| 轮次 | raw | single | multi | full | hook | 完整守卫 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 1 | 1.930 | 4.978 | 4.491 | 9.613 | 6.508 | 通过 |
| 2 | 2.668 | 6.863 | 6.201 | 11.671 | 7.514 | full P99 失败 |
| 3 | 1.922 | 4.607 | 6.030 | 11.474 | 7.395 | full P99 失败 |

完整守卫仅 1/3 通过。single 三轮均达标，但 full 仍不稳定；不能用此前独立 full 的 3/3
通过覆盖这里的失败，也不能根据两组结果断言场景顺序就是原因。

| 轮次 | full/raw 吞吐比 | hook/single 吞吐比 | 运行中已提交 Turn |
| --- | ---: | ---: | ---: |
| 1 | 98.082% | 98.623% | 4,000 |
| 2 | 100.782% | 101.833% | 4,000 |
| 3 | 98.300% | 99.753% | 4,000 |

逐项复核三轮输出中的非 lag 条件：吞吐比均 ≥95%，报告的平均 in-flight 均为 1,000，
队列满采样比例均为 0，运行中持久化和服务端写入增长检查均满足原门槛。第二、三轮 pytest
在 full lag 断言处停止，因此上述复核基于完整输出单独执行，不把失败的测试说成通过。
原始输出保留为临时目录内的 `acceptance-{1,2,3}.stdout` 与 `acceptance.json`。

## GC 和内存的机制验证

以下探针运行单独执行，不作为性能验收通过证据。

| full GC 对照 | 基线 | 原型 |
| --- | ---: | ---: |
| gen2 次数 | 9 | 5 |
| gen2 总耗时（ms） | 320.238 | 167.294 |
| 最大 event-loop lag（ms） | 47.229 | 54.311 |
| P99（ms） | 8.673 | 9.183 |
| 超过 10 ms 的采样数 | 16 | 16 |

该次对照中 gen2 总耗时下降约 48%，但 P99 和最大 lag 没有同时改善。它支持“减少回收压力”，
不支持“消除了 GC 长停顿”。带探针结果与无探针结果分开记录，不将筛掉 GC 的条件 P99 当成验收值。

另一个只测 Trace 保留开销的实验使用真实 Decoder，保留 1,000 个 Trace、64,000 个不同纳秒
时间戳的输出样本；普通 GC 开启，测量前执行一次回收。结果为：

| Python 跟踪内存实验 | 基线 | 原型 |
| --- | ---: | ---: |
| 保留字节数 | 7,342,022 | 1,853,198 |
| 峰值跟踪字节数 | 7,392,536 | 1,917,365 |
| gen0 / gen1 / gen2 次数 | 92 / 8 / 0 | 4 / 0 / 0 |

保留的 Python 跟踪内存下降约 75%。这是 tracemalloc 的分配口径，不是整个进程 RSS，不包含
全部 Arrow 原生分配；不能据此宣称总内存也减少 75%。

## 决策与停止边界

列式贯通有独立的对象开销优化价值：复用已有 Arrow 能力，消除样本 tuple/list 的往返，
不增加中间队列或兼容层。这一收益没有转化为稳定的 full P99 ≤10 ms；GC 探针仍观测到长停顿。

因此，本轮不把补丁应用到生产代码，不宣称性能缺口修复，也不继续调整全局 GC、替换
transport、引入进程隔离或放宽性能门槛。原有架构改造与工作树修改保持不变。

建议保留该补丁作为独立内存优化候选，而不是为通过守卫立即合入。若以后决定继续定位
剩余 lag，应先验证长停顿对实际逐事件接收时间戳的影响，并重新约定改动范围；不能把
event-loop lag 直接当作测量误差，或因单次通过而扩大生产改动。
