# 事件通知与定时等待审计

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

## 结论与边界

状态变化有明确生产者时，应由生产者通知等待者。唤醒后仍检查状态，通知不代表成功、提交或获得容量。
跨线程必须经事件循环线程安全入口通知；关闭、失败和取消也必须能解除等待。

此前 writer 的 1 ms 余量轮询已经改为事件通知，详见
[余量等待验证](result-headroom-followup-2026-09-28.md)。结果进程隔离与事件通知解决不同问题：
前者隔离计算/持久化，后者避免父进程大量 worker 定时醒来争用调度。
C1000/4 chunks 仍未满足目标压力，不能把此次低频通知清理当作容量达标证据。

## 本轮实现

| 位置 | 原行为 | 当前行为 |
| --- | --- | --- |
| `app/live_tui.py:child` | 每 200 ms 用 select 检查 stdin | 事件循环监听终端可读；q/信号设置 stop；退出注销 reader、信号处理器并恢复终端模式 |
| `runtime/observation.py:_sample` | 每秒采样时检查 returncode | 持有一个 process.wait 任务，退出直接通知；1 秒期限只用于诊断采样；取消采样时回收等待任务 |
| `integrations/observation_export.py:SpanQueue` | 空队列也每秒超时醒来 | 空队列等事件；首条入队唤醒后进入最多 1 秒组批等待；达到批次阈值提前唤醒 |
| Trace 收尾 | 外部直接修改 closing，等待下一次超时 | close 同时置关闭状态并通知；空闲立即退出，有积压则继续排空 |

TUI 的快照请求本身仍有 1 秒 HTTP 超时，按 q 不会取消 Run；如果正在取快照，显示进程可能等此次请求结束才退出。
这些改动保留批次上限、容量、导出失败和丢弃诊断语义，不改变正式请求事实与指标公式。

## 其他等待点

| 位置 | 等待类型 | 处理决定 |
| --- | --- | --- |
| `pipeline/results/async_writer.py` | 已由提交确认/错误/关闭触发 Event；线程队列等待命令 | 已是事件等待；保留条件复查，避免误把通知视为可用容量 |
| `app/observe.py` 控制 socket | 最多每 100 ms 排空诊断/停止包 | 仍可改为异步 socket 接收，与下一次资源采样/读取期限竞争；本轮未改。通知可能丢失，不能取消可靠结果补读 |
| Observer SQLite 增量读取 | 追平后按 poll_seconds（默认 2 秒）读取 | 保留。独立 observe/replay、通知丢失后仍能恢复；未来提交通知可提前唤醒，但游标与 SQLite 仍是真值 |
| `run --tui` 快照拉取 | 约 1 秒刷新；Rich 定时渲染 | 保留展示刷新和数据年龄更新；可改长轮询/推送，但需要相应快照 API 契约 |
| `tui --url` | 用户输入后调用 HTTP API | 阻塞输入在线程中等待，不做定时请求轮询 |
| CPU/RSS、GPU、loop lag | 分别约 1 秒、5 秒、1 秒采样 | 保留。需要在指定时间取样，没有等价的数据变化通知 |
| Scheduler 绝对到达时间、Trace 回放、重试延迟、Run 截止时间 | 到期触发 | 保留。这些计时器定义负载行为，不是轮询状态 |
| writer Queue.get 超时、Trace 部分批次等待 | 批处理截止时间 | 保留。满批可提前唤醒，未满批到期限必须处理 |
| sleep(0)、asyncio.Condition、CancellationToken | 协作让出或事件等待 | 不是定时轮询；保留 |

检索覆盖生产 Python 的 sleep、poll、wait_for、wait timeout、call_later、set_interval/set_timer，以及 Rust 定时等待。
Rust sleep 命中为测试辅助，本轮未修改 Rust。

## 撤回结果进程前的历史验证

- 定向测试：59 passed，覆盖显示进程按键/信号退出及终端模式恢复、Observer 异常退出不影响 SQLite 提交、采样取消释放等待任务、Trace 空闲关闭、首条唤醒、组批期限与满批提前导出。
- 核心物理行数 10107，低于 10200；uv lock --check 通过。
- 首轮全量：1195 passed、47 skipped、1 failed。失败为旧测试进程 mock 缺少标准 wait 方法；补齐 mock 后公开契约 3 项复测通过。最终 `uv run pytest -q`：**1196 passed、47 skipped**，292.77 秒，无 warning。Ruff 与 git diff --check 通过。


## 撤回结果进程前的本地交替对照

同一 Go fixture、C100、4 chunks、2 秒预热、10 秒测量；开启 Observation、Trace（sample_rate=1）及独立 TUI。
三对依次为 polling/event、event/polling、polling/event；对照阶段未并行执行测试或其他压测。
只有本轮四个生产文件在两个版本间切换；旧版本哈希与上一轮已归档源码哈希一致，结束后核实恢复全部文件。
每轮历史命令、哈希、原始 JSON/stdout/stderr 和退出码随报告归档；旧源码和切换脚本已按用户要求移除。所有轮次保留。

| 轮次 | req/s | 总 CPU 秒 | 总 RSS MiB | TTFT/E2E P99 ms | Metrics/Saver 队列峰值 | 压力资格 |
|---|---:|---:|---:|---:|---:|---|
| r1-event | 488.00 | 7.06 | 438.45 | 52.30/202.92 | 700/55 | pass |
| r1-polling | 484.60 | 7.07 | 435.84 | 52.28/202.46 | 800/54 | pass |
| r2-event | 489.30 | 7.23 | 442.31 | 52.27/202.39 | 639/53 | pass |
| r2-polling | 487.70 | 6.94 | 449.22 | 52.32/202.63 | 569/45 | pass |
| r3-event | 482.80 | 7.00 | 456.50 | 52.30/203.50 | 700/66 | pass |
| r3-polling | 485.10 | 6.98 | 455.73 | 52.33/202.69 | 749/60 | pass |

总 CPU 与 RSS 按 benchmark 的 client + results + observer 进程口径（历史采样未包含 display 进程）；队列峰值包含在途未确认任务。
三轮中位数：吞吐 485.10→488.00 req/s，总 CPU 6.98→7.06 秒，RSS 449.22→442.31 MiB，
TTFT P99 52.32→52.30 ms，E2E P99 202.63→202.92 ms。没有明确吞吐或 CPU 收益，不据这些小幅波动宣称加速。
六轮均无 fatal、accuracy error、writer error，完成请求数与最终 SQLite 提交数一致，压力资格均通过。
这验证 C100 下的本地功能和粗粒度退化情况，不代表 C1000 容量、真实模型服务性能或跨平台验收。

复现命令（每版三轮并交替执行）：

```bash
uv run python benchmarks/client_saturation.py --scenario full --concurrency 100 \
  --warmup 2 --duration 10 --chunks 4 --repetitions 1 --result-mode process \
  --observation --live-tui --trace --trace-sample-rate 1 --json
```


归档：[原始对照与验证记录](../benchmarks/reports/event-notification-2026-09-28.json.gz)。
包含六轮历史结果、源码哈希、首轮失败及通过的测试日志；不保留已撤回实现的代码快照。
代码未提交；未改队列容量、压力资格门槛或真实服务验收边界。

## 当前交付状态

独立结果进程及其 250 ms 健康探测已按用户要求一并删除。writer 保留事件通知，回到同步 backend 的单线程所有权；不保留远端 Future、IPC 屏障或测试兼容装配。
上面的性能表属于撤回之前的历史试验。当前实现的测试和容量边界见[线程路径交付记录](thread-results-delivery-2026-09-28.md)。
