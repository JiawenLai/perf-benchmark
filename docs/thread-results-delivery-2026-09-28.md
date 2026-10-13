# 撤回结果进程后的交付验证

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

## 提交范围

按用户要求撤回未提交的独立 Metrics/Saver 结果进程实现，恢复进程内两个单 writer 线程。
保留数据来源身份、离线准备检查、结果资格展示、Metrics 初始化/编码改进、余量事件通知，以及 Observation/TUI 事件等待。
Observation 与 TUI 的独立进程职责保持不变。

删除结果进程 Host、RPC/序列化装配、远端 Future 确认、250 ms 存活探测、线程/进程模式开关、
进程专用 profiler 和测试装配。MetricsRuntime.create / SaverRuntime.create 是唯一正式组装入口，测试同样使用它们。
历史报告与失败轮次保留为试验数据；三个相关历史归档中的旧源码、diff、变体快照和切换脚本均已移除。

## 当前可靠性边界

- Metrics/Saver 各自固定 8192 容量，包含排队与正在处理的记录；每批最多 100 条、最长组批等待 100 ms。
- Session 启动和请求准入检查上下游余量，等待可取消；不在 HTTP 收流路径等待数据库。
- 完成、故障、过载与关闭会通知等待者，唤醒后重新检查阈值和错误。
- flush 控制命令结束部分批次，等待之前的处理/发布完成；Saver flush 确认提交。
- 关闭后调用 flush 立即报错，不等待已经退出的 writer。取消等待不取消正在执行的数据库批次。
- 过载仍然使 Run 失败；SQLite 唯一权威结果，保留已提交事实，不放宽压力资格。

## 功能验证

- `uv lock --check`：通过，81 packages。
- `uv run pytest --cov --cov-config=tests/executor/coverage.ini -q`：1182 passed、47 skipped，339.15 秒；覆盖率 93.99%，无 warning。
- 随后补充关闭后 flush 检查，复测 writer 与代码规模：32 passed，0.93 秒。
- 核心物理行数 9915，低于已批准的 10200。Rust 未修改。
- 原型专用测试已随原型删除；八 Stage Mock、取消、故障、结果发布及部分结果测试保留。

## 本地容量与对照

使用现有 Go fixture，C1000、20 秒、5 秒预热。4 chunks 做三对 polling/event 交替对照，
第二对反转顺序；只改变 writer 余量等待方法，其他代码、负载与测量口径相同。
64 chunks 对事件版本执行三轮；另执行 C100/4 的 Observation + TUI + Trace 本地闭环。
所有轮次保留，测试与压测不并行。历史分进程成绩不作为当前实现的结论。

解释限制：压力资格通过只说明该轮实际并发满足配置容差，不单独证明客户端开销足够小。
若伴随低吞吐和较高 TTFT/E2E，仍需查看客户端 CPU、排队与尾延迟；不将某一轮资格通过推广为稳定容量结论。

| 轮次 | req/s | 总 CPU 秒 | 总 RSS MiB | TTFT/E2E P99 ms | Metrics/Saver 队列峰值 | 压力资格 |
|---|---:|---:|---:|---:|---:|---|
| c100-4-r1-observation | 485.60 | 13.46 | 409.59 | 51.30/202.83 | 435/347 | pass |
| c1000-4-r1-event | 444.55 | 31.57 | 330.56 | 2438.96/2591.06 | 3059/1572 | pass |
| c1000-4-r1-polling | 1437.65 | 31.37 | 397.38 | 1143.54/1304.20 | 7540/3906 | indeterminate |
| c1000-4-r2-event | 1434.55 | 28.32 | 394.97 | 879.46/1089.76 | 7350/4565 | indeterminate |
| c1000-4-r2-polling | 1244.25 | 31.36 | 378.88 | 1067.05/1218.12 | 7426/3912 | indeterminate |
| c1000-4-r3-event | 979.85 | 28.72 | 341.69 | 2380.49/2541.02 | 7506/4306 | indeterminate |
| c1000-4-r3-polling | 1220.80 | 31.69 | 380.08 | 1060.16/1208.08 | 7274/3855 | indeterminate |
| c1000-64-r1-event | 300.00 | 9.71 | 313.58 | 77.08/3242.62 | 3061/2275 | pass |
| c1000-64-r2-event | 300.00 | 9.66 | 280.22 | 434.19/3584.76 | 2574/2168 | pass |
| c1000-64-r3-event | 300.00 | 11.07 | 281.64 | 81.17/3231.16 | 2320/1889 | pass |


三轮中位数（诊断，不是合格的同压力服务性能排名）：

- C1000/4：轮询 1244.25 req/s、CPU 31.37 秒、RSS 380.08 MiB、TTFT/E2E P99 1067.05/1218.12 ms；
  事件 979.85 req/s、CPU 28.72 秒、RSS 341.69 MiB、TTFT/E2E P99 2380.49/2541.02 ms。
  事件版减少 CPU/RSS，但吞吐更低、尾延迟更高，存在性能回退风险；不宣称线程路径上的性能优化已经验收。
  压力资格分别 0/3 与 1/3，均未稳定达到 C1000 短输出目标。保留事件语义与用户要求的线程架构，不放宽压力门槛掩盖此边界。
- C1000/64 事件版：300 req/s、CPU 9.71 秒、RSS 281.64 MiB，压力资格 3/3。
- C100/4 Observation + TUI + Trace：485.60 req/s、CPU 13.46 秒、RSS 409.59 MiB，压力资格通过。
- 十轮无 fatal、writer error 或 accuracy error；最终提交 Turn 数等于成功数。所有轮次均保留。

CPU/RSS 为采样窗口内客户端与启用的 Observer/Display 进程合计，不包括 Go fixture 与采样器。
对照期间没有并行 pytest；做过轻量文件检查与 lint，不将小幅 CPU 波动解释为显著收益。
C1000 短输出仍需独立诊断事件唤醒后的调度/批次竞争和尾延迟，不能从本次数据断言单一根因。

当前复现命令（不再存在 result-mode 选项）：

```bash
uv run python benchmarks/client_saturation.py --scenario full --concurrency 1000 \
  --warmup 5 --duration 20 --chunks 4 --repetitions 3 --json
```

轮询对照只将 writer.wait_for_headroom 中的 clear/wait 替换为 `await asyncio.sleep(0.001)`，
其他路径保持相同；对照结束已核对恢复事件版本。64 chunks 使用相同命令替换 chunks 参数。
[全部原始轮次、命令、哈希和测试日志](../benchmarks/reports/thread-results-delivery-2026-09-28.json.gz)。
