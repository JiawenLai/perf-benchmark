# C1000/4：结果进程、消费水位与提交水位

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

**当前结论：短测三对交替中，结果进程组合候选吞吐中位数提高 81.4%；后续 120 秒持续测试仍未稳定通过。正式运行路径未切换，整体容量目标未完成。**

## 范围

基线提交 `bf58bee89c23b6c2b4054ffef17d9907a8bcef83`。本轮延续执行拓扑调查，修改 `benchmarks/process_results.py` 中的诊断原型及测试，使用真实 Metrics Backend、完整 SQLite schema 和现有 ResultReader。**正式 Coordinator 尚未切换；本报告不是新生产拓扑的验收声明。** 未修改计时、指标公式、资格容差，也未丢弃核心事实。

此前单执行 worker 已接近相同 fixture 的 HTTP 上限，见[执行拓扑报告](execution-topology-2026-09-29.md)。本轮把完整结果处理与执行进程隔离；CPU/RSS 没有新硬上限，但可靠交接仍有明确的记录容量，最终等待全部事实提交。

## 数据通路与所有权

```mermaid
flowchart LR
  E[执行进程：Scheduler / Engine / Rust HTTP] --> Q[有界事实与生命周期 FIFO]
  Q --> S[发送线程：最多 512 条 / 100 ms]
  S --> M[结果进程主线程：Metrics / DuckDB]
  M --> B[结果记录组批：最多 512 条]
  B --> W[结果进程单 SQLite writer 线程]
  W --> DB[(唯一 SQLite 结果)]
  M -. 消费确认 .-> E
  W -. 提交水位，经结果进程回传 .-> E
```

- 父进程事件循环不做 pickle 或 Pipe I/O；发送、接收各由一条线程负责。输入批次使用连续序号；控制命令结束当前组批，保持 FIFO 屏障。
- 消费确认表示输入事实已经由 Metrics 处理并交给有界结果缓冲，释放输入 credits。它不表示 SQLite 已提交，也不表示 Trial/Run 最终聚合已经完成。
- 提交水位使用**输出记录数**，不能把不同数量的输入事实、输出记录或 SQLite 唯一行数混成同一计数。`flush()` 等待其之前的记录提交。
- 输出按结果记录组批，跨多个输入帧积累；旧实现每个输入帧都提交不足一批的结果，放大了事务成本。
- SQLite 连接从创建、打开、写入到 finalize/close 都由同一 writer 线程拥有。Metrics 在结果进程主线程执行。两者可以重叠；没有多个 SQLite writer。
- 同时最多一个 SQLite Future 和一批 staging。512 配置下最多 1024 条派生输出在途，没有额外无界 executor 任务队列。
- 输入每通道容量实验值为 32768；Saver 输入预留两批输出空间，避免旧回执造成隐藏容量。输入等待发送、已编码及在途记录都占 credits；失败不释放为成功。
- 回执、故障和屏障驱动唤醒。100 ms 是首条到达后的组批期限，以及空闲尾批提交期限，不是请求准入的定时轮询。
- 子进程异常使 Run 失败并唤醒等待者；不自动重启或重放。已提交 SQLite 结果保留。取消控制调用不会遗失其待确认屏障。

## 资源统计边界

`ipc_bytes_in_flight` / `ipc_bytes_peak` 是已编码 IPC 帧字节，不包含尚未编码的 Python 对象，**不是完整内存预算**。记录容量有界，不声称实现了总字节容量上限。

现有 `queue_peaks` 对过程原型报告父端尚未确认的输入 credits；派生输出另外见 `output_pending_peak`，最多两批。`capacity_history` 的 Saver outstanding 包含最近回执报告的派生输出；硬容量按两批预留，不依赖回执新鲜度。

CPU/RSS 使用同一测量窗口采样的父进程与结果进程总和，排除 Go fixture。RSS 为采样峰值，不是精确系统高水位。准备数据、执行集、结果队列、DuckDB 聚合状态和基准自身用于分位数的样本不能混为同一缓存。标准 Metrics 的 DuckDB 配置有内存限制与临时溢写目录；本轮没有引入无限积累的事实列表。

Metrics 与 SQLite 的墙钟耗时在重叠版本中不能相加；线程 CPU 可以分别报告。编码时间包含在存储耗时内，不能重复计入总成本。

`last_final_turn_response_ns`、`last_fact_consumed_ns`、`last_commit_ns` 分别表示最后最终 Turn HTTP 响应、最后输入事实消费、最后提交。最后提交还包含 Trial/Run 精确聚合后的结果写入，不能把整个差值都解释成排队延迟。

## 复现

环境和每轮源文件/native 摘要见原始 JSON。固定本机 Go fixture，C1000/4、20 events/s、5 秒预热。按独占顺序运行，不与 pytest、编译或另一压测同时执行。

```bash
uv run python -m benchmarks.client_saturation --scenario full --result-owner threads --identity-mode prepared --concurrency 1000 --chunks 4 --rate 20 --warmup 5 --duration 20 --repetitions 1 --json
uv run python -m benchmarks.client_saturation --scenario full --result-owner process --identity-mode prepared --concurrency 1000 --chunks 4 --rate 20 --warmup 5 --duration 20 --repetitions 1 --writer-batch-size 512 --writer-capacity 32768 --sqlite-checkpoint-pages 8192 --writer-diagnostics --json
```

长测把 `--duration` 改为 `120`；正式短测配对关闭额外 `--writer-diagnostics`。`--result-owner process` 等开关仅供 benchmark 诊断，不是新增产品模式。

本轮比较了 100/256/512/1024 输入与输出批次、8192/16384/32768/65536 容量以及 checkpoint 8192 页。最终容量候选是多项变更的组合，不能将全部收益归因于单独的进程隔离或某个参数。提高容量本身不代表持续消费能力提高。

## 判定边界与剩余验收

现有 `trial_validity` 的 actual_pressure 与基准 HTTP 区间平均在途不同，报告保留两者，不替换公式。C1000 既有资格要求 actual_pressure ≥ 950、scheduler lag ≤ 10 ms。`formal_result_claim=false` 表示整个 benchmark 原型没有作为正式 Run 产品入口认证；即使现有资格投影为 pass，也不改变这个边界。

尚需完整控制组、120 秒三轮与 10 分钟持续测试、Observation/查询配对，以及正式 Stage Mock、取消、磁盘故障和应用层验收，才可决定产品切换。本轮诊断单测覆盖提交/消费区分、原生缓冲 IPC 生命周期、输出双批上限、失败提交保留、启动失败、子进程死亡、取消 flush 和有序组批；它们不替代全部生产验收。





## 实测结果


所有性能轮次零 HTTP 错误，结束后成功 Turn 数与 SQLite 提交 Turn 数一致。`indeterminate` 仍是压力资格未通过，不能算成功轮次。容量烟测 `capacity-smoke` 是 C4 / 0.4 秒，仅验证交接可运行，不参与性能比较。

### 单线程结果进程：组批与容量探索


| 轮次 | 秒 | req/s | actual_pressure | HTTP 平均在途 | E2E P99 ms | 客户端总 CPU s | 总 RSS MiB | 资格 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| candidate100 | 20 | 2731.00 | 625.176 | 551.938 | 205.609 | 29.82 | 439.72 | indeterminate |
| candidate256 | 20 | 3418.20 | 762.312 | 691.877 | 203.299 | 36.79 | 520.66 | indeterminate |
| candidate512 | 20 | 3722.85 | 809.860 | 745.120 | 203.560 | 39.95 | 551.00 | indeterminate |
| candidate1024 | 20 | 3519.95 | 783.665 | 700.763 | 205.081 | 38.11 | 618.20 | indeterminate |
| capacity16384 | 20 | 4539.60 | 941.856 | 906.018 | 201.548 | 48.42 | 602.80 | indeterminate |
| capacity65536 | 20 | 4418.45 | 935.515 | 883.294 | 202.355 | 49.06 | 565.70 | indeterminate |
| batch1024-capacity16384 | 20 | 4422.40 | 931.099 | 883.865 | 202.908 | 46.39 | 676.67 | indeterminate |
| batch1024-capacity65536 | 20 | 3802.10 | 890.460 | 763.914 | 209.583 | 46.22 | 569.45 | indeterminate |
| checkpoint8192 | 20 | 4662.30 | 958.895 | 933.853 | 201.811 | 48.55 | 602.36 | pass |
| capacity32768-checkpoint8192 | 20 | 4805.00 | 983.089 | 962.182 | 201.426 | 50.69 | 584.20 | pass |

前四轮固定容量 8192；`candidateN` 的输入/输出批次均为 N。其余除 `batch1024` 外使用 512。仅名称含 checkpoint 的探索轮次改变 checkpoint 为 8192 页。容量提高到 65536 没有稳定收益，因此不能将 RSS 不设硬限等同于应无限增大队列。

### 单线程结果进程候选：AB、BA、AB 短测


| 轮次 | 秒 | req/s | actual_pressure | HTTP 平均在途 | E2E P99 ms | 客户端总 CPU s | 总 RSS MiB | 资格 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| paired-1-threads | 20 | 2664.05 | 658.167 | 538.127 | 206.322 | 26.49 | 390.19 | indeterminate |
| paired-2-process | 20 | 4825.70 | 979.035 | 966.032 | 200.850 | 51.14 | 571.11 | pass |
| paired-3-process | 20 | 4792.15 | 977.228 | 960.284 | 201.218 | 51.77 | 632.34 | pass |
| paired-4-threads | 20 | 2642.10 | 644.634 | 533.995 | 206.564 | 26.10 | 413.84 | indeterminate |
| paired-5-threads | 20 | 2641.45 | 649.637 | 528.947 | 205.452 | 25.91 | 424.05 | indeterminate |
| paired-6-process | 20 | 4602.35 | 956.150 | 921.336 | 201.401 | 50.78 | 598.08 | pass |

这组 process 使用 512 / 32768 / checkpoint 8192 的组合；threads 是正式线程路径 100 / 8192 / 默认 checkpoint。三次 process 的既有资格均通过，但这不是同参数的纯进程因素实验，也不是最后重叠版本的三对验收。

吞吐中位数 threads **2642.10**、process **4792.15 req/s**，提高 **81.4%**。成功 Turn 的最后提交数量分别为 68186、120700、120129、67057、66946、116399。所有轮次原始值保留，不拿 process 的最好成绩替代中位数。

### 长测揭示持续能力不足


| 轮次 | 秒 | req/s | actual_pressure | HTTP 平均在途 | E2E P99 ms | 客户端总 CPU s | 总 RSS MiB | 资格 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| long120-1 | 120 | 4331.38 | 918.475 | 867.256 | 202.317 | 291.74 | 830.89 | indeterminate |
| overlap20 | 20 | 4855.20 | 981.904 | 971.986 | 200.589 | 53.73 | 610.97 | pass |
| overlap-batched20 | 20 | 4643.25 | 973.199 | 930.327 | 201.755 | 52.01 | 574.52 | pass |
| overlap-batched120 | 120 | 4234.38 | 954.107 | 848.988 | 202.388 | 312.94 | 782.98 | pass |
| overlap-batched120-2 | 120 | 3721.87 | 932.124 | 745.887 | 202.944 | 307.60 | 786.05 | indeterminate |

`long120-1` 使用上面的单线程结果 owner；`overlap20` 开始让 Metrics 与单 SQLite writer 重叠；`overlap-batched*` 再加入输入 IPC 的 100 ms / 512 条组批。各版本独立保留，不把中间失败并入最终候选成功中位数。

**最终重叠候选的两轮 120 秒结果为 1 通过 / 1 未通过，持续容量仍未达标。** 没有用继续扩大容量、删除慢轮、增加 HTTP 延迟或放宽资格阈值掩盖。由于短期重复性已经失败，本轮没有把候选切入正式产品，也没有以十分钟单轮去替代失败的重复验收。

IPC 输入组批把短测帧数从 12952 降到 2773，但单轮吞吐没有提高；它证明了批次密度变化，不能单独声称端到端提速。

### 长测逐项成本与完整提交


| 轮次 | 成功 / 已提交 Turn | 输入 facts | 输出 records | commits | Metrics CPU s | 存储 CPU s | 其中编码 CPU s | HTTP结束→末事实消费 s | HTTP结束→最终提交 s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| long120-1 | 543525 / 543525 | 5981777 | 2186155 | 4290 | 38.41 | 61.85 | 25.61 | 0.120 | 12.449 |
| overlap-batched120 | 532182 / 532182 | 5857004 | 2140858 | 4205 | 41.39 | 67.41 | 27.82 | 0.025 | 11.427 |
| overlap-batched120-2 | 469861 / 469861 | 5171473 | 1891799 | 3725 | 41.93 | 67.26 | 26.91 | 0.133 | 10.920 |

最后两轮派生输出峰值均为 1024 条；结束时 produced_records == committed_records、pending_records == 0。末轮编码约 26.9 CPU 秒，SQL INSERT 约 24.9、事务约 11.4，均包含在存储约 67.3 秒中。数据库已经提交并不表示 HTTP 阶段具备目标持续吞吐。

结果进程在两轮 120 秒测量窗口分别消耗 121.28 / 121.47 CPU 秒。该证据说明当前结果 owner 接近一个核的持续用量；没有 GIL 等待采样，不能把所有等待直接归因于 GIL，也不能声称多线程已充分利用多个核。

### 下一步架构收敛依据


1. 保留一个执行进程；现有证据支持将结果处理隔离，但不支持当前原型已经足够。
2. 优先量化输出中重复的指标描述、JSON 编码和完整 schema 写放大；再决定紧凑类型化存储表示。SQLite 与 Metrics 的成本都需要处理，单纯增加 SQLite writer 不会消除编码与指标成本。
3. 一次 orjson 适配隔离试验中，去掉 dataclass passthrough 的编码循环从约 0.32 秒降到 0.24 秒；但它破坏现有 dataclass 字段规范排序，不能作为未经语义验收的替换。没有修改正式编码器，也不把这个微基准当成完整容量收益。
4. 结果交接协议、故障和缓存上限可继续复用；生产切换必须再完成 contracts/runtime/Stage Mock/Observation 的同步实现，并重新进行完整负载验收。
5. 10 分钟、控制组与 Observation 配对仍待持续容量修复后执行，不能标成已通过。

## 原始记录


[完整诊断记录归档](../benchmarks/reports/result-watermarks-2026-09-29.json.gz)包含所有 22 个 HTTP 诊断/烟测 JSON、stderr、测试日志、批量运行脚本与已保存的源码版本。每轮 JSON 中记录源码摘要及原生扩展摘要。归档的 source_blobs 按内容摘要保存源码，unresolved_source_snapshots 显式列出没有保存精确快照的中间版本；不会把最终源码冒充早期轮次源码。

缺少完整源码快照的中间版本仅涉及 `capacity-smoke`、`capacity16384` 和 `capacity65536`，仍保留其完整输出和源码摘要。三对短测与三轮长测使用的精确源码均已保存。最终源码另外增加了回执连续性、数量与输出上限校验，经过行为测试；不把此前性能值当成这项后续修改的重新验收。

## 行为与工程验证

- `uv lock --check`：通过。
- `uv run pytest`：**1257 passed / 47 skipped**，281.41 秒，无 Python warning。显式真实服务/数据集及性能开关的跳过不算性能验收。
- 交接协议专属测试：**19 passed**，覆盖异常回执不释放 credits、消费与提交区分、故障/关闭唤醒、取消屏障、启动失败清理、子进程死亡、原生缓冲 IPC 和输出双批上限。
- `uv run ruff check benchmarks tests/performance/test_result_process_probe.py`、`git diff --check`：通过。
- 核心 **10054 行**，相对 HEAD 增量 0；超过 8500 预警线，低于 10200 硬限制。本轮新增逻辑为 benchmark 诊断，未把生产公共能力移出核心计数。
- 本轮未修改生产 Executor 或 Rust 生命周期，不重复进行无关 Cargo/Executor 覆盖率验收。
- 未 commit 或 push。正式拓扑切换、持续负载全部通过、控制组、10 分钟及 Observation 配对仍未完成。
