# Executor 平台库替换验证（2026-09-15）

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

> 历史 Worker 实现验证记录。当前实现与验收见 [PyO3 验证](executor-pyo3-validation.md)。

## 实现和测量契约

保留 Rust 时间戳与 Python `perf_counter_ns()` 直接同源的契约，不加入进程偏移校准。
Unix 使用 [nix 0.31.3](https://docs.rs/nix/0.31.3/nix/time/index.html) 的安全时钟 API；macOS 使用其重导出的 `CLOCK_UPTIME_RAW` 常量，Linux 使用 `CLOCK_MONOTONIC`。Windows 使用微软维护的 [windows-sys](https://microsoft.github.io/windows-docs-rs/doc/windows/Win32/System/Performance/index.html) 调用 QPC，并按整数频率换算纳秒。平台选择对应 [CPython 时钟语义](https://docs.python.org/3/library/time.html#time.perf_counter)。启动时仍验证三次时间戳是否落在 Python 调用区间内。

删除直接 libc 依赖、系统调用及手写非阻塞 Pipe。`nix::libc::CLOCK_UPTIME_RAW` 仅引用常量；依赖树中的传递 libc 仍由第三方库使用。IPC 使用 [interprocess 2.4.4](https://docs.rs/interprocess/2.4.4/interprocess/local_socket/index.html) 与 Tokio，Unix 为本地 socket，Windows 为 named pipe。正文和取消保持独立通道；prepare 有超时，关闭时父进程确认读完结果再释放连接。Windows CLI 使用 asyncio，构建取消由 taskkill 清理进程树。

## 验证范围

本地为 macOS，Rust 1.87.0。`uv lock --check` 通过；全量 Python 测试 1020 passed、14 skipped，无 warning；Python Executor 主线语句与分支合计覆盖率 94.05%，超过 90% 门槛。核心行数触发 8,500 行预警，未超过 10,000 行硬门槛。Cargo workspace debug/release 各 22 个测试通过；fmt、Clippy（`-D warnings`）及变更 Python 文件 Ruff 通过。安装后的 wheel 从包内源码使用离线 Cargo 缓存构建，191 个 Executor 测试通过。

新增 Linux/macOS/Windows CI 矩阵。当前没有运行原生 Windows/Linux 或容器验证；CI 配置不代表这些平台已验收。真实模型 E2E 依赖外部服务和数据集，本次未启用。

## 同条件性能对照

基线为提交 `106938f6` 中原有 Rust executor（直接 libc + pipe），本次不是 Go 与 Rust 对比。使用同一机器、同一 Mock 源码、相同正文哈希及参数，release 构建，每项五组交替运行。未修改性能门槛。

短请求、长流和大正文预热 0.5 秒、测量 2 秒；完整 Pipeline 和多轮预热 2 秒、测量 10 秒。短窗口数据在加入启动超时和关闭确认之前取得，请求热路径相同；10 秒数据包含最终生命周期实现。以下为五次结果中位数，箭头表示原实现 → 本次实现。

| 场景 | 并发 / 输出事件 | 吞吐 req/s | 客户端 CPU 秒 | 合计峰值 RSS MiB | E2E P99 ms |
| --- | --- | --- | --- | --- | --- |
| 非流式短请求 | 32 / 4 | 11541.5 → 11642.0 | 2.901 → 2.874 | 113.797 → 113.953 | 0.121 → 0.124 |
| 长流 | 256 / 64 | 384.0 → 384.0 | 0.536 → 0.536 | 132.906 → 132.234 | 640.286 → 640.302 |
| 1 MiB 正文 | 16 / 4 | 352.5 → 352.5 | 0.881 → 0.875 | 122.250 → 122.219 | 45.930 → 45.974 |
| 完整 Pipeline | 32 / 8 | 389.6 → 387.5 | 4.016 → 4.092 | 224.938 → 223.641 | 80.912 → 81.127 |
| 多轮 continuation | 32 / 8 | 390.4 → 388.4 | 2.700 → 2.176 | 115.891 → 115.859 | 80.853 → 81.145 |

| 场景 | TTFT P99 ms | 输出事件间隔 P99 ms | 服务端累计 Write+Flush ms |
| --- | --- | --- | --- |
| 长流 | 10.250 → 10.272 | 10.047 → 10.045 | 138.379 → 141.227 |
| 1 MiB 正文 | 15.909 → 15.811 | 11.413 → 11.504 | 21.817 → 21.980 |
| 完整 Pipeline | 10.846 → 10.903 | 10.428 → 10.509 | 205.811 → 211.687 |
| 多轮 continuation | 10.747 → 11.036 | 10.164 → 10.545 | 339.119 → 300.854 |

CPU 包含 Python host 与 Rust executor；RSS 为测量期采样合计峰值。输出事件间隔不是 token ITL。服务端数据为两个半窗口的累计 Write+Flush 时间之和，不是纯阻塞耗时或 P99；非流式场景未记录该流式写计时。

吞吐基本持平：完整 Pipeline 和多轮分别约 -0.54%、-0.51%。多轮 CPU 降低，但部分尾延迟上升，不宣称全面加速。所有对照运行无失败、取消或 accuracy error。未执行 C1000 正式性能门槛，也未以本次结果替代该验收。

实现过程中尝试过 loopback TCP；发现额外 CPU 和短请求延迟后删除，最终采用原生本地 IPC。保留实验及最终原始数据供复核：[压缩 JSON 报告](../benchmarks/reports/executor-platform-libraries.json.gz)，含基线提交、源码哈希、运行参数和全部逐次结果。
