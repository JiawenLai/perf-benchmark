# 独立结果进程：实施与本地验收

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

> 历史试验记录：用户随后要求撤回独立结果进程代码。当前运行恢复 Metrics/Saver 各自的进程内单 writer 线程；事件唤醒保留。
> 以下架构、命令、源码哈希和成绩描述当时的试验，不能作为当前实现或性能结论。归档仅保留结果、元数据和验证日志，不保存已撤回实现。
> 当前清理与复测见[线程路径交付记录](thread-results-delivery-2026-09-28.md)。


## 目标与计划

按用户确认的方向，让 Metrics 与 Saver 在同一个独立结果进程执行，主进程负责请求执行和事实交接。
保持八 Stage、Plugin 替换契约、SQLite 唯一权威结果、公式和负载资格判定。

实施顺序：

1. 保存线程版源码与 C1000/4 基线，保留失败和试验数据。
2. 建立 `spawn` 结果进程，用窄接口交接不可变事实；子进程直接完成 Metrics→Saver。
3. 验证容量、提交确认、进程死亡、启动失败、取消、父记录顺序与部分结果。
4. 接入 Coordinator、Observation 和本地基准；交替比较线程控制组与进程版，执行完整测试。

## 技术实现

```text
主进程
  Scheduler → SessionRunner → Rust HTTP
                    ↓ 不可变事实
              Metrics Host（8192，批次 ≤100） ─┐
  生命周期 → Saver Host（8192，批次 ≤100） ───┤ 有界批量 IPC
                                             ↓
结果子进程（一个进程、一个 backend owner thread）
  Metrics Backend → 结果组装 → Saver Backend → SQLite（事务 ≤100）
                                             ↓
  父进程 Exporter / Observer / TUI → ResultReader
```

使用标准库 `ProcessPoolExecutor(max_workers=1, mp_context=spawn)`，在两个 Host 各自 8192 条
总额度内流水交接多个批次，另有一个低频存活探针。Future 中的事实也占用额度，只有确认后
才释放；没有第三条事实队列。
已有 multiprocess serializer 只用于一次性 Plugin 启动配置；高频事实使用标准 multiprocessing
序列化，注册 MappingProxyType reducer 保留不可变 mapping。没有新增依赖。

标准库采用 spawn、序列化交接和显式生命周期的说明见
[Python multiprocessing 文档](https://docs.python.org/3/library/multiprocessing.html)。

### 保持的边界

- 各 Host 的容量包含尚未完成的批次和 IPC；控制屏障保守计入容量。8192 不是待序列化队列之外
  再加一个无限传输缓冲。
- Metrics 结果不回传主进程再发给 Saver。低频 Trial/Run 报告仍返回公共 Host，沿原有流程汇总和保存。
- Metrics 批次发现 Saver 仍有未确认记录时，先确认此前 Saver 父记录已经交接到串行结果进程；避免 Session 启动态晚于终态落盘。
  这条顺序屏障不等待事务回应，容量仍只在事务确认后释放；flush 和生命周期屏障等待完整确认。
- 屏障立即结束当前部分批次，`flush()` 等待的是计算及提交确认。取消等待不取消已经接受的事实。
- 子进程异常或死亡使 Run 失败，不自动重启或重放未确认批次。已提交 SQLite 仍可读取；未提交
  数据不能恢复，也不会宣称全部完成。
- SaverContext 的取消原因在 RPC 边界双向同步；Run 的取消先停止准入，再处理已接纳的终态事实。
- Plugin 的 `open_reader()` 在实际读取结果的进程内调用。SQLite/DuckDB 连接不跨进程。
- 以 Python 脚本调用 Coordinator 时，入口需要 `if __name__ == "__main__"` 保护，符合 spawn 的导入要求。
- 正式 CLI 没有线程模式配置；`--result-mode threads` 只存在于 benchmark 控制组。
- 核心上限由用户明确批准调整至 10,200 行，8,500 行预警不变；IPC 和生命周期按核心计数。

### Observation 的读法

Metrics 的 writer 时间是父进程一次完整结果交接的耗时；Saver 的 processed 由子进程提交确认更新，
包含内部派生的 Turn/Attempt/Session 等记录。Saver processing=0 是最近一次回应时的事务状态，
不是实时空闲判断。正式覆盖和结果有效性仍从 SQLite/ResultReader 读取。

性能采样分别记录主进程、结果进程，以及启用时的 Observer CPU/RSS，并给出这些进程同次采样
的 RSS 合计。Go fixture、采样器和 resource tracker 不包含在此合计中；RSS 合计可能重复计算共享页。

## 试验过程

第一轮进程原型使用 `queue.join()` 等待全部 Saver 队列，出现额外的 100 ms 组批等待。
原始记录保留为 pilot，未计入最终对照。随后改为显式 FIFO 屏障；每个批次仍最多 100 条。

同步 IPC 版的三轮短输出吞吐为 1117.8、975.25、1002.0 req/s，线程控制组为
1281.0、1422.45、1427.75 req/s。该版本出现回退，未作为最终容量验收结果。改进版允许
多个批次在同一额度内交接；生命周期屏障等待全部在前批次确认，失败 backend 停止处理后续数据。
新增测试在旧 Host 上失败，改进后验证本地队列取空不代表额度释放、异步错误早于 finalize 生效。

流水版第一组完整 19 轮对照发现：C1000/64 线程组 3/3 通过压力资格，进程版 0/3 通过。
父记录顺序屏障等待提交回应，额外串行化了本可继续交接的工作。改为只等待父记录完成提交给串行进程，
保持事务确认释放容量及 flush 的语义。专门测试验证未提交记录仍占容量，已有进程端到端测试验证父子落盘顺序。
单轮筛查的 C1000/64 压力恢复至 96.7%；这一单轮未作为最终验收。

取消测试发现，取消 Future 后 writer 写入其结果会导致消费线程异常。现在在执行命令前使用
`set_running_or_notify_cancel()`：尚未开始且已取消的命令跳过，已开始的命令完成处理。

独立 Stage 测试在本地直接装配 Host；Coordinator 的八 Stage 替换测试实际跨进程执行。
旧 Mock 的父进程内存计数改成测试专用共享日志，Saver Mock 实现原契约已有的 `open_reader()`。

## 可复现命令

```bash
uv lock --check
uv run pytest --cov --cov-config=tests/executor/coverage.ini -q

# 自动启动本地 Go fixture；不需要模型服务。
uv run python benchmarks/client_saturation.py --scenario full \
  --concurrency 1000 --warmup 5 --duration 20 --chunks 4 \
  --repetitions 3 --result-mode process --json

# 同条件的线程控制组；64 chunks 对照只替换 --chunks。
uv run python benchmarks/client_saturation.py --scenario full \
  --concurrency 1000 --warmup 5 --duration 20 --chunks 4 \
  --repetitions 3 --result-mode threads --json

# 本地 Observation 完整链路。
uv run python benchmarks/client_saturation.py --scenario full \
  --concurrency 1000 --warmup 5 --duration 20 --chunks 64 \
  --repetitions 3 --result-mode process --observation --json
```

正式对照每轮交替模式，第二轮反转执行顺序；采样期间没有并行 pytest。
线程控制组使用同一版本 Host 和在途容量计数，保持公平的容量语义；它不是旧 HEAD 的精确历史 checkout，
不能用本轮与历史轮次之间的差异声称长期性能提升。
进程退出码仅表示执行/事实完整性，压力是否达标必须读取 `trial_validity`。
`average_in_flight` 是 20 秒测量区间，资格报告的 actual_pressure 使用既有 overall offering
区间，二者不能混为同一个统计窗口。

## 验收结果

### 功能与边界

- `uv lock --check` 通过，81 packages；修改的 Python 文件 Ruff 与 `git diff --check` 通过。
- `uv run pytest --cov --cov-config=tests/executor/coverage.ini -q`：**1188 passed、47 skipped**，
  311.97 秒，无 warning；执行链语句/分支综合覆盖率 **93.99%**，门槛 90%。
- 核心 **10088** 行，相对 HEAD（按当前规则）+209，低于已批准的 10200 硬门槛。
- 覆盖真实子进程隔离、Plugin 替换、8192 含在途记录、事务最多 100 条、父记录顺序、
  双向取消原因、取消 flush 等待、启动失败、消费失败、空闲子进程死亡、部分结果和恰好一次清理。
- Rust 未修改；真实模型服务、真实数据集及外部 Observation stack 的显式测试继续跳过。
- TypeSafe 的适用机会仍限于运行外的字段候选辅助选择；本次 IPC、计时、公式与故障判定保持确定性。

### 性能结论

进程隔离功能已完成，**C1000/4 容量目标未完成，当前改造未通过整体性能验收**。
实际压力不足的轮次全部保留为 indeterminate，不降低 5% 容差，不扩大队列、事务或丢弃事实。
最终逐轮数据及资源开销如下。

最终固定源码系列共 19 轮，期间源码哈希无变化。19 轮均无 writer/协议准确性错误，最终提交 Turn 数等于成功数。
这仅证明本次正常路径事实完整；压力资格通过率如下。

下表数值为三轮中位数（TUI 为单轮），压力列为最小值至最大值。CPU 为客户端、结果进程及启用时
Observer 的合计 CPU 秒；RSS 为这些进程同次采样的合计峰值。压力不同，不能将这些延迟直接用于
同条件胜负或 Pareto 排名。TUI 使用 1 秒预热、3 秒测量，其余使用 5 秒预热、20 秒测量。

| 并发 / chunks / 模式 | 压力通过 | req/s | CPU 秒 | RSS MiB | TTFT P99 ms | E2E P99 ms | 实际压力范围 |
|---|---:|---:|---:|---:|---:|---:|---:|
| c10 / 4 / tui | 1/1 | 50.00 | 0.63 | 412.00 | 51.82 | 202.19 | 9.77–9.77 |
| c100 / 4 / process | 3/3 | 494.65 | 10.09 | 321.03 | 51.22 | 201.37 | 98.75–98.84 |
| c1000 / 4 / process | 0/3 | 1081.20 | 40.63 | 439.64 | 1015.53 | 1170.89 | 412.78–436.59 |
| c1000 / 4 / threads | 0/3 | 1255.80 | 32.10 | 374.58 | 1072.45 | 1257.15 | 543.62–881.35 |
| c1000 / 64 / observation | 2/3 | 300.00 | 12.67 | 547.56 | 424.48 | 3578.38 | 933.32–959.80 |
| c1000 / 64 / process | 2/3 | 300.00 | 11.31 | 440.92 | 56.31 | 3240.64 | 938.28–962.66 |
| c1000 / 64 / threads | 3/3 | 300.00 | 10.53 | 342.98 | 121.89 | 3276.27 | 967.60–975.10 |

短输出进程版三轮实际压力仅为目标的 41.3%～43.7%，不能作为 C1000 合格样本。线程组也未通过。
64 chunks 的顺序屏障修正使进程版从前一系列的 0/3 恢复至 2/3，但尚未稳定达到线程组的 3/3。
Observation 开启后同样仅 2/3 通过；不能声称没有可测的运行干扰。

#### 最终逐轮数据

队列峰值为采样得到的 queued + unacknowledged task 数，含控制屏障；不能据此推断瞬时精确最大值。

| 轮次 | req/s | 实际压力 | CPU 秒 | RSS MiB | TTFT P99 ms | E2E P99 ms | Metrics/Saver 峰值 | 资格 |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| c10-4-r1-tui | 50.00 | 9.77 | 0.63 | 412.00 | 51.82 | 202.19 | 110/10 | pass |
| c100-4-r1-process | 491.75 | 98.84 | 10.35 | 321.03 | 51.22 | 201.36 | 501/37 | pass |
| c100-4-r2-process | 495.00 | 98.75 | 9.20 | 321.23 | 51.18 | 201.38 | 779/78 | pass |
| c100-4-r3-process | 494.65 | 98.75 | 10.09 | 307.05 | 51.26 | 201.37 | 900/73 | pass |
| c1000-4-r1-process | 1364.40 | 421.34 | 39.26 | 461.94 | 571.00 | 735.52 | 6436/940 | indeterminate |
| c1000-4-r1-threads | 1255.80 | 656.24 | 32.10 | 374.58 | 1072.45 | 1257.15 | 7474/3869 | indeterminate |
| c1000-4-r2-process | 1001.15 | 412.78 | 42.86 | 439.64 | 1022.56 | 1203.49 | 6292/934 | indeterminate |
| c1000-4-r2-threads | 469.20 | 881.35 | 32.32 | 332.88 | 2641.80 | 2793.82 | 6393/2975 | indeterminate |
| c1000-4-r3-process | 1081.20 | 436.59 | 40.63 | 438.47 | 1015.53 | 1170.89 | 6358/987 | indeterminate |
| c1000-4-r3-threads | 1358.30 | 543.62 | 30.52 | 380.16 | 866.50 | 1049.13 | 7426/3923 | indeterminate |
| c1000-64-r1-observation | 263.15 | 933.32 | 13.26 | 547.56 | 624.50 | 3777.66 | 5398/851 | indeterminate |
| c1000-64-r1-process | 300.00 | 961.80 | 10.70 | 440.92 | 55.50 | 3227.01 | 4726/639 | pass |
| c1000-64-r1-threads | 300.00 | 967.60 | 9.76 | 342.98 | 121.89 | 3276.27 | 3673/1836 | pass |
| c1000-64-r2-observation | 300.00 | 954.46 | 12.44 | 556.80 | 166.34 | 3320.61 | 4999/778 | pass |
| c1000-64-r2-process | 269.10 | 938.28 | 11.44 | 440.97 | 320.33 | 3516.77 | 5403/737 | indeterminate |
| c1000-64-r2-threads | 300.00 | 975.10 | 11.25 | 337.11 | 148.90 | 3301.42 | 2960/2472 | pass |
| c1000-64-r3-observation | 300.00 | 959.80 | 12.67 | 487.72 | 424.48 | 3578.38 | 4051/578 | pass |
| c1000-64-r3-process | 300.00 | 962.66 | 11.31 | 422.88 | 56.31 | 3240.64 | 4999/659 | pass |
| c1000-64-r3-threads | 300.00 | 969.20 | 10.53 | 364.50 | 60.72 | 3263.30 | 3187/2570 | pass |

#### Observation 快照覆盖

最后抓取时三轮均 ready=1、backlog=0、Hook drops=0、degraded=false。这是各自抓取时刻的状态，
抓取发生在最终收尾之前，不代表最终 Run 的采集覆盖已达到 100%。Turn 数如下；快照 Unix 时间
直接记录在归档的 Prometheus 文本中。

| C1000/64 轮次 | 快照已观察成功 Turn | 最终提交 Turn | 快照 Unix 时间 |
|---|---:|---:|---:|
| 1 | 7096 | 7263 | 1790595040.943833 |
| 2 | 7455 | 8000 | 1790595083.924779 |
| 3 | 7488 | 8000 | 1790595249.7020092 |

TUI + Observation + 本地 Trace 冒烟检查通过；该检查不能替代真实服务 Trace 关联验收。


### 判断与后续工作

1. 不能把分进程本身当成容量修复。同步 IPC 曾使吞吐退化，流水交接和顺序屏障修正解决了
   具体等待问题，但额外序列化、进程资源以及单结果执行者的计算/存储工作仍然存在。
2. 4 chunks、20 chunks/s 的 fixture 请求持续时间约 0.2 秒；维持 C1000 理想上需要约 5000 req/s。
   当前吞吐与该需求差距明显，队列只能吸收突发，不能提供持续处理能力。这不是放松准确性门槛的理由。
3. 目前不能由这些数据断言剩余主因全是 SQLite、GIL 或 IPC。下一次容量改动应先在结果子进程内
   分开测量 Metrics 计算、结果编码、SQL、事务退出，以及父进程序列化/屏障等待，用固定事实回放
   与完整 HTTP 路径相互校验；仅修改占主导的部分。SQLite 已使用 WAL/NORMAL 和批内多行 SQL，
   不应把这些已有能力再次列为待实现优化。
4. 当前代码留在工作区、未 commit/push。按 C1000/4 修复目标，不建议将这次切换作为性能优化合入；
   功能正确与容量达标是两个不同的验收项。本报告不声称真实 vLLM/SGLang 验收完成。

完整原始轮次（含失败原型、低吞吐轮次、CLI 失败）、命令、源码哈希及验证日志：
[结果进程试验归档](../benchmarks/reports/result-process-isolation-2026-09-28.json.gz)。



## 后续定位与修复

本文保留进程隔离初次验收的数据。随后定位到余量等待的 1 ms 轮询开销，具体改动、交替对照及仍未达到的容量目标见
[结果进程余量等待后续](result-headroom-followup-2026-09-28.md)。
