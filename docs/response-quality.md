# 独立响应检查

`response_quality.enabled` 是独立总开关，默认 `false`。关闭时不创建正文缓冲、质量队列、临时目录、子进程或 judge 客户端。规则检查和 HTTP judge 各有子开关；开启总开关时至少启用一个检查器，并显式配置所有资源上限。配置见 [示例](../examples/response-quality.yaml)。

它检查回答内部的明显异常，不判断答案是否符合问题或参考答案。规则识别异常控制字符、可疑连续重复和配置之外的文字脚本；默认不限制文字脚本。正常代码、emoji、多语言、引文和专名不因此判错，规则结果只是疑似分类。judge 只收到回答和固定 `judge-v1` 规则，没有工具、原问题、参考答案、reasoning 或 tool arguments；不保存 judge 的自由文本，仅接受限定状态、原因枚举和有限分数。

## 执行边界

原生协议 Decoder 在既有解析中捕获回答，Rust 共享预算持有回答的预留空间。每个实际执行的 Attempt 独立检查，重试不覆盖之前的检查；单轮、末轮及 live continuation 使用独立正文所有权。Chat、Completions 和 Responses 支持文字响应；非文本为 `not_applicable`。没有文字、部分输出、失败、取消或捕获失败不会变成完整通过。启用时只支持一个候选；多候选及 Completions echo/多 prompt 在发送前拒绝。

HTTP 接收和完成时间仍取原测量边界。Python 事件循环只移交不透明句柄；专用发送线程分块读取，子进程接收线程写 `.part` 后原子发布 `.ready`，规则与 HTTP judge 在子进程处理。响应收发不等待评判，队满、磁盘/内存/文件上限、评判超时或子进程退出记录检查错误并继续原负载。正式 Saver writer 故障仍使 Run 失败并保留已提交事实。

这不是零干扰保证。原生文本复制、IPC、临时盘、子进程 CPU/RSS 和共享硬件竞争均有成本；开启前需用固定负载做开关对照。模拟服务测试不能证明真实服务性能。

## 有限资源配置

| 设置 | 约束 |
| --- | --- |
| `max_response_bytes` | 单回答 UTF-8 字节上限；超限不截断后声称完整 |
| `memory_bytes` | 主进程活跃/排队原生回答预留的总字节数，至少能容纳一条回答 |
| `pending_responses` | 待交接及等待提交确认的正文数上限 |
| `spool_bytes` / `spool_files` | 临时正文总字节/文件上限，删除成功才归还额度 |
| `worker_memory_bytes` | 同时检查任务的正文/编码/判定副本预留预算，每槽 `32 × max_response_bytes + 262144`；至少容纳一槽，实际并发不超过预算可容纳的槽数 |
| `worker_concurrency` | 子进程同时执行检查的任务上限 |
| `queue_timeout_seconds` | 任务排队时限 |
| `judge.timeout_seconds` | 单次 HTTP judge 总时限 |
| `drain_timeout_seconds` | 质量收尾开始后的评判时限，并截断到实际 `Run.finished_at + 七天 - 一秒` 之前；不跳过正式提交确认 |
| `spool_directory` | 可选临时目录，只清理带所有权锁的本功能目录，不恢复历史评判 |

IPC 正文片段最多 64 KiB，发送者只有一个；管道背压及接收线程分块写盘限制在途复制。预算不是整个进程组 RSS 的硬限额；解释器、线程栈、HTTP 库及内核缓冲另占空间，部署时需测量峰值。

judge 响应最多 8192 字节，仅接受严格 UTF-8；内层判定文本最多 4096 字符。在 JSON 对象分配前，外层和内层分别限制最多 128 个结构符号及 16 层嵌套，超限记录 `invalid_verdict`。固定 256 KiB 预留覆盖这些有界解析对象、编码缓冲与事实副本；正文相关副本使用每回答字节的 32 倍保守预留。该值是所有权预算，不是采样得到的真实分配数或系统 RSS 限额。

judge 开启时必须指定完整 `endpoint`（如 `http://judge-host:9000/v1/chat/completions`）、`model`、`timeout_seconds`；可选 `api_key_env` 指向环境变量。没有默认远端、默认模型或本地模型加载，不隐式复用被测 GPU。URL 不接受凭据或查询参数；正式事实只保留模型标识、版本和配置指纹。

可选 `judge.enable_thinking` 只接受布尔值或 `null`。默认省略该请求参数；显式配置时发送
`chat_template_kwargs.enable_thinking`，并进入 checker 配置指纹。它取决于服务的模板支持，
不保证任意模型都接受。固定输出上限下只返回 reasoning、未给出判定 JSON 时，仍记录
`invalid_verdict`；不自动加大输出预算或切换模板后重试。

## 正式结果与结束

每个 Attempt × 已启用 checker 有一条不可变 `ResponseQualityFact`：`pass/fail/inconclusive/not_applicable/error`、完整性、字符数、结构化原因、检查时间及配置身份。字符数是覆盖诊断，不是 token 数。相同终态重复提交幂等，冲突拒绝。配置在首个请求前可靠提交；期望集合来自已提交 Attempt 和冻结检查器集合，未进入正文队列的请求也计入对账，缺失与 unmatched 显式可见。

所有事实复用 Saver 单 writer、8192 条容量和批事务，每条质量事实占一个位置。同一正文全部 checker 的批提交 receipt 成功后才删除临时正文，不逐条全局 flush。质量状态独立于 HTTP/Run 成败；通过率必须同时查看缺失、错误、partial 和覆盖率。

规则和 judge 各自完成后独立发布事实并记录各自的起止时间。judge 阻塞或超时不丢弃已经完成的规则判定；收尾只为缺少终态的 checker 补错误。排队耗时从正文交接到获得检查槽计算，与 checker 执行时间分开。

停止发压及请求 drain 后先完成性能 Metrics，再收尾质量，最后 Saver finalize、Exporter 和封存。`Run.finished_at` 与性能窗口保持原结束时间，质量进度使用独立阶段 `collecting/draining/finished`。截止后未完成项记错误，已提交终态不改写。正式提交可能晚于检查截止，提交失败不能删除尚未确认的正文。

Run 的 wall-clock 和 monotonic 结束时钟只记录一次；质量收尾失败或取消可以更新终态，不能把这段收尾耗时写回已完成的性能窗口。

父进程通道关闭使子进程退出。异常退出不重评；下次启动仅在父/子所有权锁都释放后清理遗留正文。突然断电不保证立即删除，缺失检查由正式记录推导。清理失败保留 `cleanup_pending` 并报告失败。

检查期限、资源退出和正式提交是三个边界：进程 terminate/kill 与传输线程退出共用固定两秒等待；目录清理另有两秒等待。Python 无法强制结束卡住的线程，未退出的资源继续持有所有权，不能声称清理成功或提前删除仍在使用的正文。可靠提交回执可超过上述期限；这不延长正式 HTTP 指标窗口。

资源关闭超时后，由单个后台收尾线程继续等待迟退出的子进程、传输线程和已有清理任务；正常关闭不创建此线程。等待期间保留所有权和 `cleanup_pending`。资源退出且正式提交回执全部成功后才删除临时目录；正式写入失败时保留目录，资源退出后仍释放所有权。后台完成不把原来的关闭超时或写入失败改记为成功，也不延长调用方的固定关闭期限。

若后台收尾线程构造或启动失败，撤销其 pending 标记、尝试释放当前已闲置的资源并继续报告失败；仍存活的资源保留所有权和 `cleanup_pending`。此时原有资源回调仍可重试释放，但不能保证后续自动清理完成。

`response_quality_state` 提供 worker PID、实际槽数、每槽预留、当前/峰值副本预留、活动任务、排队总耗时/最长耗时、pending 和 spool 峰值等有界标量。`active_checkers` 表示正在占用槽的回答任务数；预留字节不等同于实测 RSS。进程组 CPU/RSS、FD、临时盘与封存峰值由独立验收采样记录。

SQLite 质量明细和 Parquet details 从 `Run.finished_at` 起保留七天，永久 summary 只保留无正文聚合。`ResultReader.quality_summary()` 与 `quality_page()` 是统一读取边界；旧 schema 直接拒绝，无迁移。正式 SQLite、Parquet、日志和 Trace 不保存回答、prompt 或评分自由文本。

工作台显示简要覆盖、错误和检查阶段；完整查询与看板配置见 [Grafana 指标访问](grafana-metric-access.md)。外部导入的质量报告保持原有身份，不与本功能合并。
