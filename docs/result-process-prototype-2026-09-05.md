# Metrics/Saver 独立结果进程原型

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

> 历史实验记录：该原型未进入生产主线。2026-09-15 已删除原型脚本、专属测试和
> `--result-process` 入口。下文代码路径与命令仅对应当时版本；原始报告保留作为测量证据。

基线：`04ebe7997eb4c29b992cd12a317bc04cc4345598`。本轮按
[方案评估](execution-isolation-evaluation-2026-09-05.md)落实第一步架构验证。
原型只位于 `benchmarks/result_process.py`，通过现有 `client_saturation.py --result-process`
启用；生产 CLI、八个 Stage 契约、Metrics/Saver Plugin、SQLite schema 和指标公式未修改。

## 执行边界

请求进程保留 Scheduler、Engine、Executor、Collector 事实快照及有界 IPC producer。
一个由已有 `multiprocess` 依赖以 spawn 启动的结果进程重新构造选定的 Metrics/Saver Plugin，
运行现有 MetricsRuntime 和 SaverRuntime。Metrics 计算后的 Attempt/Turn/Session 结果在子进程
直接转给 Saver，不返回请求进程；Trial/Run 收尾汇总仍通过现有 Host 调用返回。
数据库连接从创建到关闭由子进程的单 Saver writer thread 独占。

IPC 使用本地有序 Pipe 和 pickle protocol 5，局部 MappingProxyType reducer 保留嵌套冻结结构，
不注册全局 reducer。配置工厂的启动序列化由已有 multiprocess/dill 完成；没有添加依赖、
class-path 配置、自动发现或第二套 Plugin catalog。Pipe 只处理本工具自身创建的可信子进程数据。

父侧用已有 AsyncBatchWriter 作为唯一 IPC 组批所有者，每批最多 100 条、首条后最多等 100ms。
子侧 Metrics 直接把预组批数据交给既有 owner thread，不重新等待第二个 Metrics 组批周期。
Saver 仍使用原有独立的 100 条/100ms 提交批处理。

Metrics 和 Saver 各有共享的 8192 条记录预算，包含父侧待发送、Pipe 在途、子侧队列及处理中的记录。
父侧 transport queue 的 16384 个位置只承载这两份预算已预留的记录，不是一份额外的容量许可。
Metrics credit 在计算和转交 Saver 后释放，Saver credit 在后端提交完成后释放；任何阶段无法
预留全部记录时整批拒绝并使运行取消/失败，不扩大队列，不丢弃核心事实继续报告成功。
计数界限不等于任意 response_samples 长度下固定字节内存上限。

批次 ACK 仅表示子进程接收。Metrics flush 另行等待计算及结果转交，Saver flush 另行等待
实际提交。启动、普通控制、失败通知和退出确认均走同一有序通信通道；失败监听无需依赖下一次请求提交。

## 原型迭代中的失败

最初版本每个 IPC 批次等待 Metrics 完成后才发送下一批，导致编码与计算串行。
两次 C1000 均在预热期触发 Metrics 8192 条预算过载，不能把它们低负载下的 lag 当性能成绩。
修正为接收 ACK 与处理/提交 barrier 分离后，正常运行完成 8000/8000 请求。
诊断运行得到约 13.024ms 和 7.589ms P99 lag，后者开启了采样 profile；二者不作为最终配对验收。
最终比较采用下文固定代码、无 profiler 的交替运行结果。

## 验证范围

可靠性测试覆盖嵌套冻结对象序列化、子进程和单 writer 所有权、flush 后可读提交、
Attempt 与 Turn 独立记录、两份预算整批拒绝、已接收及处理中记录仍占用预算、
编码失败、异步 writer 失败、子进程硬退出、启动失败，以及与原线程 Host 的 SQLite 事实/指标对照。
另用同一 HTTP/SSE harness 验证错误响应、断流、流内错误、取消和过载后的已提交结果。

本原型借用了 Host 的私有 writer 调用入口和受控 facade；这用于测量架构边界，不能直接作为
生产 API 发布。生产迁移前仍需处理：

- 核心源码 7998/8000 行预算下的模块重整，不能把公共能力留在 benchmarks 来规避门槛。
- 进程硬退出后数据库 Run 终态的持久化收口；本原型证明父侧失败通知和已提交数据保留，
  不声称失去 writer 后数据库终态会自动变为 failed。
- 子进程仍存活但后端永久阻塞的 watchdog 与排空期限；正常路径以可靠 flush 为准，
  不能把强杀包装成成功提交。
- 第三方 Plugin 工厂可序列化性、长时间运行、大规模正文及 response_samples 的完整容量验证。
- 全场景多轮性能与真实模型 E2E；本轮局部成绩不替代完整性能验收。

CPU 报告区分请求 Host 与结果进程；两者相加不包括独立服务端和可选 Observer。
RSS 若相加，仅表示进程各自生命周期高水位之和，不是同一时刻的总内存峰值。

## 三组 C1000 对照结果

固定 C1000、64 个输出事件、每路 20 events/s、4096-byte fixture、5 秒预热和 20 秒测量。
顺序为线程/结果进程/结果进程+Observation，随后反转，第三组为线程/结果进程+Observation/结果进程。
每轮各自启动服务端、请求进程及所需子进程；本任务没有同时运行测试或第二份压测。

| 组 | 原线程 P99 lag ms | 结果进程 P99 lag ms | 结果进程 + Observation P99 lag ms |
| --- | ---: | ---: | ---: |
| 1 | 13.981 | 8.549 | 11.318 |
| 2 | 30.733 | 30.795 | 10.491 |
| 3 | 22.250 | 8.502 | 119.581 |

不能用中位数 8.549ms 掩盖结果进程第二轮的失败。结果进程 off 三轮只有两轮满足全部
数值检查；on 三轮均超过 10ms，其中第三轮实际平均在途仅 811.7、输出事件比例 79.1%，
该轮本身也未达到目标负载。线程第二、三轮输出事件比例为 94.7% 和 94.9%。

第三组运行期间的进程快照显示 PyCharm 约 153% CPU，音视频服务约 62%、WindowServer 约 34%，
还有摄像头及其他应用活动。这不是持续的背景负载测量，也不能证明异常只来自这些进程；
它说明本次比较不具备排除外部干扰的条件。本任务没有停止用户应用，也没有删除或挑选异常轮次。
因此结论是**尚未通过性能验收，不能据此批准生产迁移**；也不能据此证明结果进程在安静环境下
必然无法达标，或把 lag 差值解释成纯 GIL/IPC 耗时。

可靠性结果与性能结果分开看：

- 结果进程 off 三轮均完成并提交 8000 个 Turn；on 前两轮为 8000，第三轮为 6851。
  线程第二轮为 7748，其余为 8000。数量减少的轮次是固定时间下执行量下降，所有实际执行
  请求均已收口并提交，未将少执行的请求伪报为成功或失败。
- 九轮均无请求失败/取消、准确性错误、decoder overload、writer error 或资源清理错误；
  所有已启动 transport 均已收口，子进程正常退出，两个记录预算归零，Observation 未 degraded。
- 九轮源端前后半段写入耗时增长均通过原有检查，正文大小和 fingerprint 一致。
- 请求 Host + 结果进程的测量窗口 CPU 中位核数为 0.682，线程路径为 0.599；on 为 0.662，
  后者**未计 Observer CPU**。环境干扰下，这些数值只用于描述本轮资源消耗，不作为稳定开销增幅。
- 关闭 Observation 的结果进程数据通道每轮传输约 16.8MB；profile 诊断轮中父侧编码累计约 271ms，
  每批编码 CPU P99 约 0.738ms。该诊断覆盖预热/执行/排空，不能和稳态 lag P99 相减归因。

[全部原始记录、早期失败原型运行和逐轮数值检查](../benchmarks/reports/result-process-04ebe79.json.gz)。
没有重跑完整五路径、多并发、多输出长度验收，也没有生成五轮 bootstrap 置信区间。
上一轮 Go 数据属于更早的运行时段，不能直接当作这九轮的同期受控对照。

复现单轮结果进程：

```bash
uv run --extra observation python benchmarks/client_saturation.py \
  --scenario full --concurrency 1000 --warmup 5 --duration 20 \
  --chunks 64 --rate 20 --repetitions 1 --result-process --json
```

去掉 `--result-process` 为原线程路径；增加 `--observation` 启用 Observer。
`--profile` 只采样请求进程及 IPC 编码，不能声称它包含子进程 Metrics/Saver CPU profile。


## 最终静态与功能检查

- `uv lock --check`：通过，未新增或更改依赖。
- Ruff、compileall：本轮变更通过。
- `uv run pytest`：545 passed、11 skipped，无 warning；包含 17 项新原型测试。
- 核心行数：7998，仍低于 8000 硬门槛；生产源码未修改。
- `uv run pyrefly check benchmarks/result_process.py tests/performance/test_result_process.py`：0 errors。
  原型 facade 明确使用动态 port 类型，不意味着它已满足可直接发布的生产 Host/Backend 静态契约。
- harness 的 Pyrefly 为 43 errors；在同一配置下对 HEAD 文件复查也是 43 errors，错误消息集合一致。
- `uv run pyrefly check perf_benchmark`：189 errors、6 warnings，为既有生产代码诊断；未扩大本轮范围修复。
- 默认全仓 `uv run pyrefly check`：456 errors、6 warnings，包含已有 benchmark 与测试代码；全仓类型检查仍未通过。
- 显式真实模型 E2E、完整五路径性能 guardrail 和真实大数据集性能测试未执行；这些 skip 不计为通过。

本轮实现与报告尚未 commit。下一次性能复验应先取得可控的安静运行环境，使用相同负载和
全部轮次验证 off/on 的稳定性；在此之前保留原型，不迁入正式执行路径。
