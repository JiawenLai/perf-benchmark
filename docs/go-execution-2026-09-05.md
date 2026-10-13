# 独立 Go 执行进程：实现与验证

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

2026-09-05，基线 `04ebe7997eb4c29b992cd12a317bc04cc4345598`，本机 macOS / Apple Silicon / Go 1.26.6。
这是正式 `openai-chat` 执行路径。

Python 负责请求构造、Scheduler、ExecutionEngine、live Session 历史、Metrics 与 Saver。
Go 负责 HTTP 收发、原始 bytes 的接收时间、SSE 分帧、OpenAI JSON/usage/工具调用解析与输出条件取消。
具体协议位于 `plugins/executor/openai_chat/go`，公共进程和 HTTP Host 位于 `runtime/goprocess`。
旧 Python OpenAI decoder 和 `decoder_workers` 设置已删除；通用 Python HTTP/Duplex 扩展仍独立工作。
SQLite schema 7 / standard-window-v4、指标公式、Trial 参数、cache salt 与 Trace 传播契约保持原语义。
完整接口见 [Plugin runtime](plugin-runtime.md#go-http-执行) 与 [架构说明](architecture.md#请求接收与解析)。

正文以有反压的二进制 IPC 分段传送，不拼成完整 Python bytes 或 Base64；Go 为当前 Attempt 接收一份正文。
因此 Go 侧另有约 active C × request body 的工作集。取消走独立控制 socket；即使正文发送阻塞，重复取消
也必须等待发送/响应结算后再释放 mmap。worker 死亡使 Run 失败，已提交的 SQLite 结果保留。

macOS CLOCK_UPTIME_RAW / Linux CLOCK_MONOTONIC 与 CPython perf_counter_ns 使用同一单调时钟，
启动时三次往返校验，不做近似偏移映射。macOS 已实测；Linux 仅完成交叉编译，未在 Linux 主机执行。
Go 对同一已读取块的解析耗时不进入该块的测量时间，但 Go 调度、GC、缓冲和前序解析仍可能推迟下一次读取。

Go 源码、go.mod 和 go.sum 随 wheel 发布，Trial prepare 时构建 worker，复用 Go 构建缓存。
需要 Go >= 1.23；首次运行需要模块下载可达，或者预先在 `perf_benchmark/` 执行 `go mod download`。
编译失败直接失败。SSE 使用标准库 bufio.Scanner 提供有界缓存；go-sse v0.11 的 EOF 补发和字节额度
语义未通过现有契约测试，因此未采用该依赖。

## 相同负载的交错对照

full 场景，C=1000，每请求 64 个输出事件、20 events/s、正文 4096 bytes、warmup 5 s、测量 20 s。
Python 从基线 commit 导出到临时目录运行；正式 Go 使用当前工作区。三轮顺序为 Python/Go、Go/Python、
Python/Go。所有轮次均保留，包括过载失败轮次。JSON 原始记录：
[native-go-migration-04ebe79.json.gz](../benchmarks/reports/native-go-migration-04ebe79.json.gz)。

| 轮次 | 路径 | 主进程 loop lag P99 ms | 目标事件率达成 | TTFT P99 ms | 主进程 CPU s | 主进程 + Go CPU s | 结果 |
|---|---|---:|---:|---:|---:|---:|---|
| 1 | Python | 14.370 | 96.63% | 93.377 | 11.321 | 11.321 | 成功，8000 Turn |
| 1 | 正式 Go | 2.994 | 98.70% | 63.800 | 3.507 | 14.227 | 成功，8000 Turn |
| 2 | Python | 14.635 | 96.72% | 95.633 | 11.281 | 11.281 | 成功，8000 Turn |
| 2 | 正式 Go | 2.552 | 98.74% | 57.859 | 3.402 | 14.109 | 成功，8000 Turn |
| 3 | Python | 7.740 | 9.32% | unavailable | 1.778 | 1.778 | writer 过载，保留 2000 Turn；测量无效 |
| 3 | 正式 Go | 3.199 | 98.32% | 61.194 | 3.948 | 14.534 | 成功，8000 Turn |

Go 隔离显著降低了 Python 主进程的调度延迟和 CPU 负担，但两进程合计 CPU 高于两个成功的 Python
基线轮次，约增加 25–29%。这是本次实现的明确取舍，不代表总 CPU 优化。

Go 三轮在测量窗口内的两进程 RSS 合计采样峰值为 291.2–299.8 MiB；每 100 ms 由外部进程采样，
不能与基线整个生命周期的 ru_maxrss 直接作内存增减结论。CPU 采样起止偏差均随原始记录保存。
原始网络 read 次数和字节数没有跨生产 IPC 暴露，正式 Go benchmark 对这两列返回 unavailable (`null`)。
外部采样器使用项目已有的 psutil，列入 dev/test 依赖，不进入生产请求计时路径。

## 完整性能门槛

保持原门槛：loop lag P99 <= 10 ms、吞吐/occupancy >= 95%、服务端写入耗时不持续增长、
没有请求/准确性/队列错误、资源收尾完整。C=1000、warmup=5 s、duration=20 s、64 输出事件、20 events/s。
5 个场景各 3 轮，15 轮全部通过，测试用时 422.79 s。

| 场景 | 三轮 loop lag P99 范围 ms | 目标事件率达成范围 |
|---|---:|---:|
| raw | 4.630–7.417 | 97.89–98.51% |
| single | 1.288–2.214 | 99.00–99.42% |
| multi | 1.307–1.581 | 99.39–99.55% |
| full | 2.316–3.049 | 98.48–98.73% |
| hook | 1.386–1.827 | 99.33–99.44% |

[完整门槛原始记录](../benchmarks/reports/native-go-guardrail-04ebe79.json.gz) 保存命令、每轮数据和实测源文件 hash。
性能测量后补充了未进入 HTTP 前的超时分类、取消结果 retryable=false 和控制连接只关闭一次的修正；
这些失败/清理分支由后续 Go race 与完整 Python 测试验证，普通成功收流的打点和处理路径未修改。
这些数据只覆盖本机与该负载，不代表任意硬件或更高并发均已验收。

## 最终验证

- `uv lock --check`：通过。
- `uv run pytest -q`：551 passed、11 skipped，无 warning；跳过项为显式启用的真实数据/模型/性能测试。
- 显式启用真实 Ollama E2E：2 passed，覆盖 30 个流式 Turn 和 10 个非流式 Turn。
- `go test -race ./runtime/goprocess ./plugins/executor/openai_chat/go`：通过。
- Go 测试覆盖 EOF 截断、所有分片边界、CR/LF/CRLF、BOM、多行 data、1 MiB 限额、工具调用、reasoning、
  usage、部分 continuation、取消、超时、服务端错误，以及延迟解析不改变已读 bytes 的时间戳。
- 集成测试覆盖重复取消、IPC 正文阻塞时 mmap 所有权、worker 退出/被杀与 SQLite 已提交结果保留。
- wheel 解包后构建 Go worker：通过；不包含旧 OpenAI Python decoder 或 Go 测试源。
- Linux/amd64 交叉编译：通过；未作 Linux 运行时验证。
- 全仓类型检查：`uv run pyrefly check --min-severity warn` 为 0 errors、0 warnings。
  后续修复覆盖原有 455 errors、6 warnings；保留原检查规则，没有新增忽略项或排除路径。
- 核心生产 Python/Go/SQL 共 8,861 行。用户已批准本次将硬门槛改为 9,000；目标仍为 6,000。

没有 commit 或 push；此前的执行隔离/结果子进程实验及报告保留。
