# PyO3 Executor 验证记录

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

本文保留首次进程内迁移的历史结果；当前实现与验收状态见 [Executor 批量交接验证](executor-batch-validation.md)。

## 实现与测量边界

五协议生产路径为 Python 请求准备 → PyO3 类型转换 → Rust Hyper HTTP/SSE/Decoder → AttemptResult → 原有 Metrics/SQLite。生产标识仍为 `native-rust`；执行架构为 `pyo3-in-process`。没有 Worker、IPC、Trial 编译或备用后端。Tokio 运行时进程内共享，Trial 独立拥有任务和连接池。

Reqwest 的上传取消实验发现：对端停止读取时，取消请求 Future 后，底层连接仍可能持有 mmap 正文。用户明确选择保留零拷贝并改用 Hyper。现实现显式拥有连接驱动任务，取消或不安全复用时 abort 并 join；返回终态前等待全部正文引用释放。服务端提前返回成功或错误也遵守这一规则。

正文跨 Python/Rust 交接使用 PyO3 buffer protocol 与 `Bytes::from_owner`；允许不可变 bytes 和 BlobStore 注册的 sealed 只读 mmap。不会将 memoryview 转为 bytes，也不拼接完整请求体。HTTP 请求体以共享底层内存的最多 64 KiB 分段发送；这不承诺 TLS 或内核发送零拷贝。

每个活跃 Attempt 独占连接租约，包括 HTTP/2；同一 Session 的串行 Turn 可复用连接。Trial 并发请求各自持有连接，避免取消一个请求时破坏其他请求的连接任务。代理读取环境变量，未启用操作系统代理发现，与替换前的 Reqwest feature 配置一致。

保留同源单调时钟的三次区间检查；收到非空 HTTP bytes 后、SSE/JSON 解码前打点。完成事实冻结后才执行有界清理。应用读取时间不代表内核或网卡收包时间；输出事件间隔不等同于 token ITL。

## 已完成的本机验证

本机 macOS arm64 / CPython 3.12。详细环境与源码哈希随性能原始记录保存。

- Cargo workspace debug/release：各 26 项测试通过，包含实际缓冲指针共享、任务 panic、TLS HTTP/2 复用及原有五协议解码测试。
- Cargo fmt、Clippy `-D warnings`、`uv lock --check` 通过。
- 全量 Python 测试：1,034 passed / 14 skipped，无 warning；随后新增的跨事件循环用例在专项测试中通过。
- `PYTHONMALLOC=debug` 下 28 个原生生命周期/HTTP 用例通过，无 warning。
- 核心 9,506 物理行，超过 8,500 预警线，低于 10,000 硬门槛，未调整门槛或归属以规避统计。
- Executor Python 语句与分支合计覆盖率 95.38%，超过 90% 门槛。
- 构建 wheel 与 sdist；wheel 含扩展、类型声明及 HTML 资源，不含 Rust 源码和 Cargo 文件。sdist 含 30 个 Rust 文件、8 个 Cargo manifest、Cargo.lock 和固定 toolchain。
- 在源码目录之外安装 wheel，193 个五协议 Executor 用例通过；再从解压 sdist 独立构建 wheel 成功。
- 资源用例覆盖只读伪装的可变输入、未注册 mmap、非连续输入、提前 GC、上传背压取消、重复取消、提前 HTTP 响应、started 顺序、Trial 关闭及取消等待 Future。

正文引用最终释放通过 Tokio 阻塞线程池执行，并等待完成；不会在 HTTP I/O 线程等待 GIL。专用测试持有 GIL 时验证 Tokio 计时器仍能推进。

## 验收边界

Linux、Windows、macOS Intel 及其他 CPython 版本尚未在原生环境运行；CI 已配置对应平台/解释器矩阵，配置不等于已验收。Docker daemon 当前不可用，非 root 离线容器尚未运行。镜像采用多阶段构建，运行层没有 Rust/Cargo。

本机没有 rustup/Miri；未声称通过 Miri。缓冲适配器使用真实 CPython buffer protocol，不能以 Miri 替代实际网络和取消测试。真实模型 E2E 仅在服务及数据集条件具备时运行，本轮未宣称真实服务验收。

进程内可捕获的 Rust task panic 转成工具故障；进程 abort、内存破坏等不再具有 Worker 崩溃隔离保证。

## Worker → PyO3 配对性能

使用[实际 Worker 源码快照](../benchmarks/reports/executor-pyo3-worker-baseline.tar.gz)，包含未提交改动；没有用 HEAD 替代。源码快照排除生成缓存、历史报告和 `.DS_Store`；原始 snapshot.json 保留完整冻结哈希。新旧各从独立源码位置导入，每个场景五对交替顺序运行。Mock 服务端源码完全相同，正文首请求 SHA256 在每个场景中新旧一致。50 次均无失败、取消、事实错误或工具故障。

共同参数：预热 2 s、测量 10 s、trial 连接池、release 扩展/Worker、启用相同 benchmark profile。短请求 C32/非流式/4 输出；长流 C256/64 输出/100 事件每秒；大正文 C16/1 MiB/4 输出/100 事件每秒；Pipeline C32/8 输出/100 事件每秒；continuation C32/两轮/8 输出/100 事件每秒。机器仍有常驻系统及企业安全进程，未声称裸机隔离；测试/构建任务不与正式配对压测并行。

下表为五次测量的中位数，单元格为 **Worker → PyO3**。CPU 是测量窗口累计秒数：旧版 host + worker 总量，对比新版整个 Python/Rust 进程。RSS 为同步采样的组合峰值，采样间隔 100 ms；不是累加各进程历史峰值。

| 场景 | 请求/s | CPU s | RSS MiB | TTFT P99 ms | E2E P99 ms | loop P99 ms | 输出事件间隔 P99 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 短请求 | 11180.900 → 11921.500 | 14.374 → 19.836 | 116.453 → 111.078 | unavailable | 0.168 → 0.489 | 0.146 → 0.723 | unavailable |
| 长流 | 383.900 → 384.000 | 2.985 → 3.318 | 142.828 → 134.031 | 10.288 → 11.220 | 640.323 → 641.337 | 1.076 → 1.429 | 10.059 → 10.094 |
| 大正文 | 274.000 → 318.500 | 9.546 → 3.340 | 126.094 → 107.766 | 23.025 → 24.785 | 53.452 → 55.513 | 0.968 → 1.495 | 11.991 → 12.863 |
| 完整 Pipeline | 383.500 → 389.300 | 4.048 → 4.245 | 225.203 → 221.094 | 11.001 → 10.764 | 81.099 → 80.847 | 3.480 → 2.982 | 10.565 → 10.389 |
| 多轮 continuation | 382.900 → 384.200 | 3.010 → 2.877 | 116.438 → 108.938 | 11.831 → 11.737 | 81.981 → 81.818 | 2.395 → 2.328 | 10.986 → 10.821 |

服务端每次 Write+Flush 的平均耗时中位数（ms，Worker → PyO3）：

- 长流：0.003509 → 0.004284。
- 大正文：0.023347 → 0.017143。
- 完整 Pipeline：0.007639 → 0.007497。
- 多轮 continuation：0.012865 → 0.012752。

该服务端读数包含 Write+Flush 调用耗时，不是单独的内核写阻塞时间，也不是 P99。非流式短请求没有对应写分段统计，保持 unavailable。

### 性能结论

大正文吞吐提高约 16%，CPU 窗口消耗降低约 65%；完整 Pipeline 和 continuation 基本持平。不能称为所有场景均加速：短请求吞吐提高约 7%，但 CPU/请求由约 0.128 ms 增至 0.166 ms，P99 E2E 由 0.168 ms 增至 0.489 ms，存在稳定回退。长流 TTFT 也略高。

已修复 I/O 线程等待 GIL 的问题，短请求 P99 E2E 从初版约 1.1 ms 降至约 0.5 ms；试验 Tokio 1/2/4 线程未消除剩余差距，因此没有添加线程数配置或按单场景调整默认值。**正确性与交付路径通过，不代表“无稳定性能回退”验收通过；该项仍未满足。**

### 原有 C1000 门槛

按既有参数运行 raw/single/multi/full/hook，各三次；C1000、预热 5 s、测量 20 s、64 输出事件、每请求 20 事件/s，阈值未改。**测试失败，未按较低并发的成功结果替代验收。**

- single/multi/hook 三轮请求均成功，无事实错误；event-loop P99 均低于 10 ms。
- full 前两轮在预热阶段触发 Metrics `BatchWriterOverloaded`，分别保留 1,000 / 830 个已提交 Turn；收尾 native active_count 为零。第三轮完成，但 loop P99 为 10.591 ms，超过 10 ms。
- raw 第一轮 loop P99 为 16.238 ms，也超过门槛。
- 随后冻结 Worker 以相同 C1000 full 参数复测三次：前两轮成功，第三轮同样 Metrics 队列过载。队列过载可在旧架构复现，不能全部归因于迁移；也不能据此宣称新实现已通过门槛。没有扩大队列、删减事实或放宽阈值。

### 正文大小与内存

额外按 C4、trial 池、预热 2 s、测量 10 s、4 输出事件/100 事件每秒，在每个正文大小下各运行 Worker/PyO3 一次。Mock 原有正文上限为 16 MiB，因此选择 1/4/8 MiB；32 MiB 背压取消由专项测试覆盖。该组属于内存诊断，不替代五次配对性能验收。

| 正文 | 组合 RSS 峰值 MiB，Worker → PyO3 | loop P99 ms，Worker → PyO3 |
| --- | ---: | ---: |
| 1 MiB | 119.000 → 105.812 | 2.698 → 2.751 |
| 4 MiB | 131.234 → 107.156 | 2.731 → 2.407 |
| 8 MiB | 151.312 → 127.219 | 2.742 → 2.492 |

三组均成功，未出现 BufferError 或资源清理错误。共享底层指针由 Rust 单元测试直接验证；RSS 采样结果本身不证明整个网络栈零拷贝。

## 原始证据与交付状态

[原始验证数据](../benchmarks/reports/executor-pyo3-validation.json.gz) 包含 50 次正式配对、初版 GIL 诊断、线程数试验、6 次正文增长诊断、15 次 C1000 原始记录、3 次旧 Worker C1000 复测、环境/源码哈希、复现脚本和验证日志。

最终补充检查：核心规模及原生生命周期共 38 项测试通过；`uv lock --check`、Ruff、fmt 和 `git diff --check` 通过。

代码实现、五协议正确性及本机安装路径已完成。短请求性能回退、C1000 门槛及未运行的平台/容器仍是明确的未验收项。本次没有 commit、push 或发布包，也没有修改 `.zvec-grep` 与无关研究文档。
