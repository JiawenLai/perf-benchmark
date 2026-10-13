# Rust Executor 主线清理与覆盖率

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

> 历史 Worker 清理记录；当前执行架构见 [PyO3 验证](executor-pyo3-validation.md)。

本轮以 `c09f0dc6` 的 Rust Executor 为基线，删除已经没有生产调用者的 Python 执行模板。
这次清理不改变协议、配置、AttemptResult、SQLite schema、测量公式或性能验收门槛。

## 删除与保留

- 删除 `runtime/http.py`、`http_executor.py`、`response.py`、`sse.py`、`duplex.py`。
- 删除旧 Python 解码线程池、SSEDecoder、HTTP/Duplex 演示插件的四个专属测试文件。
- 删除 Python 内部输出计数/首输出定时器及结果转换路径；这些控制由 Rust 执行。
- 删除旧 decoder worker 数、队列、overload 和 cleanup 字段的基准选择与检查。
- `runtime/request.py` 保留分段正文、请求规格、Trace 传播、准备任务收口和正文释放。
  `rust_executor.py` 管理 Cargo/IPC/worker 生命周期和 AttemptResult 交接。
- `snapshot_http.py` 仍被 Responses、Embeddings 和 Rerank 调用，只做设置校验和请求准备。
  Chat 内容组装还服务离线 recorded 数据集，因此保留并补测离线重建与 mmap 释放。
- aiohttp 参考客户端移入 `benchmarks/raw_http.py`，只用于独立同条件性能对照，不被生产包调用。
  独立 Go Mock 服务端保留。

## 用例如何迁移

删除的是旧实现的专属测试，不删除仍然有效的测量与资源不变量：

- SSE 的 UTF-8/BOM、CR/LF/CRLF、多行/空 data、事件大小重置移到 Rust Framer 测试。
- 正文准备中取消、重复释放、关闭失败、构建失败直接覆盖 Python → Rust 的当前生命周期。
- 按业务输出计数取消、首输出后计时、外部取消来源和部分结果，使用真实 Rust worker + HTTP。
- started 必须先于 result；提前取消不能伪造 started；非法 IPC 必须失败并结算等待者。
- 五个协议保留真实 HTTP 测试，并补充配置/正文拒绝、缓存 usage、固定长度、function_call、
  非流式工具 continuation、Responses 拒绝与未知内容类型检查。

## 覆盖率门槛

Python 执行链使用 `tests/executor/coverage.ini`，统计全部 Executor Python 源码及公共 request、
snapshot_http、rust_executor、attempt 模块。开启分支覆盖率，语句与分支综合门槛为 **90%**。
没有添加生产文件/错误分支排除规则。

```bash
uv lock --check
uv run pytest --cov --cov-config=tests/executor/coverage.ini --cov-report=term-missing
```

全项目覆盖率另外使用 `uv run pytest --cov=perf_benchmark --cov-branch` 测量；不要将 Executor
局部覆盖率称为整个仓库覆盖率，也不要将 Python 覆盖率当作 Rust 覆盖率。

Rust 使用 LLVM 原生计数器统计公共 Host 与五个协议全部 `src/*.rs`，不计测试代码和第三方依赖。
采集环境为 macOS arm64、Rust 1.87.0 / LLVM 20.1.4、llvm-cov/llvm-profdata 20.1.5。
覆盖率构建设置 `RUSTFLAGS='-C instrument-coverage'`，并关闭优化和 LTO，避免优化后的第三方
泛型函数产生 profile hash mismatch；这是独立覆盖率采集，不用于性能比较。正常 release 测试另跑。

采集顺序是同一插桩构建下运行 Cargo workspace 测试、Python Executor/取消/请求生命周期测试，
用 `LLVM_PROFILE_FILE` 收集退出时的计数器，再用 `llvm-profdata merge -sparse` 合并、
`llvm-cov export` 输出统计。编译缓存和原始 profile 留在临时目录，不写入生产包或 Git。

## Python 验证结果

最终全量运行 **1,032 passed / 14 skipped**，无 warning。
跳过项是显式启用的真实模型/数据集、Alloy 堆栈及机器性能验收。
Executor Python 统计包含 938 条可执行语句和 340 个分支：

- 语句覆盖：901/938 = **96.06%**。
- 分支覆盖：306/340 = **90.00%**。
- 综合覆盖：(901+306)/(938+340) = **94.44%**，通过 90% 门槛。
- 公共请求准备 95.24%、Rust 桥接 92.81%、公共 snapshot 请求准备 100%。

这些百分比限定于配置列出的执行链代码；全量 pytest 仍运行其他主线模块的用例。
`uv lock --check`、Ruff 和 `git diff --check` 通过。

## Rust 覆盖率实测

原生可执行行覆盖率 **962/1024 = 93.95%**，包括五协议与公共 Host，未排除低覆盖文件。

| 源码 | 行覆盖率 |
| --- | ---: |
| 公共 HTTP | 96.07% |
| 公共 IPC | 93.40% |
| SSE Framer | 100% |
| Chat decoder | 98.76% |
| Completions decoder | 91.76% |
| Responses decoder | 80.39% |
| Embeddings decoder | 89.83% |
| Rerank decoder | 93.75% |

公共入口和五个 binary main 均为 100%。Rust 原生覆盖率不是分支覆盖率；不能据此声称所有错误分支
都已覆盖。完整逐文件计数及生产源码 SHA-256 见 [覆盖率记录](../benchmarks/reports/executor-cleanup-coverage.json)。

Cargo debug/release 各 21 项测试通过；同一插桩构建的 Python → Rust 集成测试 215 项通过。
fmt、Clippy（`-D warnings`）通过，最终 LLVM 统计没有 mismatch warning。
wheel 安装到源码树外后，使用离线 Cargo 运行五协议 Executor 测试，191 项通过；检查确认旧五个模块
未包含在 wheel 内，`runtime/request.py` 和全部 Rust 源码正常分发。

核心为 8,732 物理行，比基线减少 1,037 行；超过 8,500 预警线、低于 10,000 硬门槛。
没有改变核心分类或门槛。

## 验证边界

本轮验证清理后的行为、覆盖率和安装完整性，不构成新的 Go/Rust 性能对照。
此前 C1000 性能门槛及 Linux 离线容器的未完成验证仍见 [Rust 替换验证](rust-executor-validation.md)。
真实模型/数据集、Alloy 堆栈和机器性能验收只在显式前置条件可用时执行。
