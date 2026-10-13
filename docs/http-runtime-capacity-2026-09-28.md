# C1000 短输出：内存容量实验与 HTTP 运行时隔离

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

## 结论与交付边界

基线为 `5f219c77`。本次修复了一个可复现的客户端阻塞问题：HTTP 任务与获取 Python GIL 的结果交接任务共用 Tokio worker。桥接 worker 同步阻塞时，其他请求的 socket 读取也会受阻。

HTTP 改用同进程内专用 Tokio runtime，结果转换、Python 通知与正文导出释放仍在 PyO3 runtime。没有恢复独立结果进程，没有修改时间戳、指标公式、准入资格、8192 队列、100 条批次或失败语义。

C1000/4 的收流尾延迟明显改善，但**仍未稳定达到目标压力**。这是一项已定位问题的修复，不能称为 C1000 整体容量验收通过。更大的结果队列没有消除持续处理瓶颈。

## 内存限制究竟是什么

当前代码没有进程 RSS 硬上限；Metrics 的 DuckDB `memory_limit=512MB` 是数据库内部预算，并不限制整个进程 RSS。另有 Metrics/Saver 各 8192 条记录的可靠交接容量。

本轮单独改变交接容量和准入余量阈值，避免把两种行为混为一谈。所有扩大容量的开关仅存在于 benchmark harness，正式 Run 不新增配置。

## 方法

- 本机 macOS arm64、CPython 3.12，现有 Go inference fixture；C1000，5 秒预热，20 秒测量，4 chunks。120 秒实验另列。
- 默认配置的 native 对照不启用新增 writer diagnostics。更改容量的筛查启用计数器，因此不能直接把小幅差异当成正式收益。
- 默认容量按旧、新、新、旧、旧、新顺序执行。首个旧版与一次短 Cargo 测试重叠，保留原始记录但排除干净基线中位数；最后补测旧版一轮。其余性能轮次不与编译或测试并行。
- CPU 为客户端 CPU 秒；RSS 表中为客户端进程高水位 MiB，非进程树瞬时 RSS；不含 Go fixture。数据库处理耗时包含墙钟等待，不能解释为纯 SQL CPU。
- 原始结果、每轮命令、退出状态、native 二进制 SHA256、harness 与 fixture SHA256 保存在 `benchmarks/reports/http-runtime-capacity-2026-09-28.json.gz`。所有失败与不合格轮次保留。

## 默认队列：HTTP runtime 对照

| 轮次 | req/s | CPU 秒 | RSS MiB | TTFT P99 ms | E2E P99 ms | Metrics/Saver 峰值 | 压力资格 |
|---|---:|---:|---:|---:|---:|---|---|
| 1 旧版，伴随短测试 | 1430.60 | 28.18 | 371.88 | 1006.20 | 1167.41 | 7344/4390 | indeterminate |
| 2 修复 | 1821.05 | 25.27 | 433.30 | 55.99 | 208.57 | 6208/4328 | indeterminate |
| 3 修复 | 1802.80 | 25.08 | 456.28 | 55.70 | 216.65 | 5812/4034 | indeterminate |
| 4 旧版 | 1220.60 | 29.99 | 391.14 | 1160.34 | 1355.52 | 6852/4049 | indeterminate |
| 5 旧版 | 1177.30 | 29.64 | 397.41 | 1469.51 | 1753.75 | 7130/4319 | indeterminate |
| 6 修复 | 1353.20 | 25.73 | 406.84 | 59.67 | 206.23 | 7498/4655 | indeterminate |
| 7 旧版补测 | 1634.65 | 29.12 | 445.98 | 942.90 | 1097.72 | 6743/4278 | indeterminate |

干净三轮中位数：吞吐 1220.60 → 1802.80 req/s（+47.7%）；CPU 29.64 → 25.27 秒（−14.8%）；RSS 397.41 → 433.30 MiB（+9.0%）；TTFT P99 1160.34 → 55.99 ms；E2E P99 1355.52 → 208.57 ms。

这是同一配置下的**客户端瓶颈诊断**，实际压力均未达标，不能用于服务性能排名。第三轮修复版吞吐仍有明显波动，不能只引用最好一轮。

64 chunks 控制各一轮：旧版/修复均 300 req/s、压力 pass；TTFT P99 83.14/53.11 ms，E2E P99 3253.24/3202.79 ms，CPU 9.45/10.08 秒，RSS 365.88/354.72 MiB，队列峰值 5608/2478 与 3329/2556。此控制仅排查明显回退，不证明跨负载稳定收益。

## 扩大内存队列的实验

旧版 20 秒筛查，每种配置一轮：

| 容量/等待阈值 | req/s | CPU 秒 | RSS MiB | TTFT/E2E P99 ms | Metrics/Saver 峰值 | 压力资格 |
|---|---:|---:|---:|---|---|---|
| 8192/2048 | 1311.05 | 29.98 | 376.61 | 1316.45/1500.45 | 7676/4275 | indeterminate |
| 32768/2048 | 1579.75 | 28.07 | 411.27 | 1292.82/1462.24 | 6538/4350 | indeterminate |
| 131072/2048 | 1474.60 | 29.21 | 411.59 | 1021.84/1208.35 | 7070/4058 | indeterminate |
| 32768/8192 | 477.80 | 32.51 | 317.45 | 2789.91/2941.52 | 5428/4713 | pass |
| 131072/32768 | 374.60 | 32.38 | 331.59 | 4719.83/4870.41 | 3725/9150 | pass |

阈值仍为 2048 时，额外容量未被使用。提高阈值后，两个 writer 的余量等待累计均为零，但吞吐下降、HTTP 尾延迟升到秒级。这里的压力 pass 不能代表客户端健康：请求长时间不完成也会维持较高在途数。

旧版 120 秒验证（均在第 20 秒做过一次 1 秒 macOS native sample，有诊断扰动）：

| 容量/阈值 | req/s | CPU 秒 | RSS MiB | TTFT/E2E P99 ms | Metrics/Saver 峰值 | 实际压力 |
|---|---:|---:|---:|---|---|---:|
| 8192/2048 | 1324.35 | 170.95 | 791.91 | 1071.94/1256.28 | 7672/4590 | 559.38 |
| 131072/32768 | 218.63 | 182.25 | 353.73 | 5997.51/6150.02 | 3388/1368 | 993.87 |

sample 捕获 `deliver_result` / `deliver_settled` → `Python::attach` → `take_gil` → 条件变量等待，发生在 Tokio worker 上。调用栈只能定位阻塞位置；原生回归测试和对照压测共同验证隔离的作用。

修复后再测 131072/32768：1829.85 req/s，CPU 25.93 秒，RSS 622.19 MiB，TTFT/E2E P99 54.73/208.14 ms，队列峰值 11045/36805，实际压力 527.65，仍 indeterminate。额外队列增加了积压与内存，没有得到相应吞吐收益。

这一轮 Saver 最终处理 210868 条记录、2111 批，write 墙钟累计 27.74 秒；Metrics 为 572212 条、5734 批、10.38 秒。Saver 的累计 waiter-seconds 为所有等待者之和，不能与单次 Run 时长比较。最后两队列 outstanding 均为零、submitted 等于 written。

### 近似取消缓冲约束：1048576 容量、1048576 等待阈值

这两轮仅测试大缓冲诊断，不把配置加入正式 Run。

- **20 秒**：3246.60 req/s，CPU 33.83 秒，RSS 1180.61 MiB，TTFT/E2E P99 52.18/202.62 ms，队列峰值 Metrics 16211 / Saver 211214。两个 writer 的余量等待均为零，但实际压力只有 777.89，仍 indeterminate。最终提交 80323 个成功 Turn，未丢失事实。末次队列清空快照位于测量窗口结束后约 22.6 秒；整个命令用时 50.11 秒。
- **120 秒**：命令在 186.88 秒后因 harness 的 `client benchmark completion` 超时而退出 1。没有输出完整 JSON，吞吐、RSS 峰值、压力资格均记为未知，不能推断 OOM、队列过载或成功。没有提高完成时限重跑来掩盖这次失败。
- 超时轮已提交的 SQLite 保存在 `results/diagnostics/http-runtime-capacity-2026-09-28/results.db`（被 Git 忽略，约 2.17 GB 加 WAL）。只读检查发现 232765 个 Turn、232765 个 Attempt、234580 个 Session；Run 仍为 running、没有 finished_at，属于外部终止后的部分结果，不能当作成功 Run。已将数据库与 WAL/SHM 一起移出临时目录保留。
- 归档保留这轮 stderr、命令、退出码、binary hash、已提交行数及数据库路径。未完成轮没有被从结果集中删除。

因此，应精确描述内存收益：**更大缓冲能提高短时吞吐，但代价是约 1.15 GiB RSS、大量积压和更长收尾；本轮仍未获得 C1000 合格且持续稳定的运行。** 没有队列余量等待时压力仍不达标，也说明后续不能只优化 Saver，需要继续测量 Python 准备、提交、结果交接与准入之间的时间。

## 实现与生命周期

专用 HTTP runtime 在首次 submit 时创建、进程内复用；创建错误发生在消耗 PreparedBody 前。HTTP task 的 JoinHandle 捕获 panic，桥接任务仍统一处理错误、取消其他任务、等待 Bytes owner 释放并通知 settled。连接 driver 继承 HTTP runtime；每个 Trial 保持自己的任务和连接池。

回归测试使用独立 TCP server，阻塞全部桥接 worker 后提交请求，要求网络解码在解除阻塞之前发生。它模拟同步桥接阻塞，避免依赖 Python 字节码间不确定的 GIL 交接。旧实现必须失败，新实现通过；现有 panic、取消和 buffer 生命周期测试继续执行。

## 复现

```bash
uv run python benchmarks/client_saturation.py --scenario full --concurrency 1000 --warmup 5 --duration 20 --chunks 4 --repetitions 3 --json
uv run python benchmarks/client_saturation.py --scenario full --concurrency 1000 --warmup 5 --duration 20 --chunks 4 --writer-capacity 131072 --writer-headroom 32768 --writer-diagnostics --json
```

对照两个 native 构建时，先分别构建保存二进制，再顺序运行新进程；使用 `uv run --no-sync` 或 `.venv/bin/python` 防止自动重建覆盖实验版本。归档中的 binary hash 用于核对版本。

## 尚未解决的部分

C1000/4 仍受结果消费与准入影响；不能通过取消 RSS 约束或压力资格要求宣布解决。下一轮需要把 Saver 编码、事务、GIL 等待分别计时，结合单位请求产生的实际记录数测持续处理能力，再优化占主导环节。不能仅凭本轮 write 墙钟把 SQLite 判为根因。

真实 vLLM/SGLang、其他操作系统和 free-threaded Python 均未在本机验收。TypeSafe 不进入此确定性热路径；离线字段候选建议边界保持不变。

## 验证记录

- 前 17 轮容量与 native 对照均无 fatal、writer error 或 accuracy error；最终提交 Turn 数等于成功数。压力不合格轮次均保留。
- 新增网络隔离回归：旧代码出现 `HTTP reads stalled behind blocked Python bridge workers`，修复版通过。
- Cargo debug/release workspace tests、fmt check、Clippy `-D warnings` 均通过。
- `uv lock --check`、新增 Python 文件 Ruff、`git diff --check` 通过。
- 核心 9924 行，比 HEAD 增加 9 行，低于 10200 硬门槛。
- 首次全量 Python 覆盖率测试：1184 passed、48 skipped、1 failed，覆盖率 93.99%。失败为 TUI 子进程 5 秒就绪等待超时，当时并行运行 Cargo 编译，尚不能仅凭这一点确定原因。未更改超时；随后 TUI 独占复测 8 passed。
- 随后独占全量复测：1186 passed、47 skipped，302.59 秒；执行链覆盖率 93.99%，无 warning。真实模型服务等显式外部条件仍跳过。
