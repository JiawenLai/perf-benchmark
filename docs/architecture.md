# 八阶段 LLM 基准内核

## 固定数据流

| Stage | 输入 | 输出与责任 |
| --- | --- | --- |
| loader | 数据集配置 | 有界 raw Arrow batch |
| normalization | raw Arrow batch | canonical Arrow batch 与 PayloadRef |
| selector | canonical Arrow stream | 筛选后的完整 Session rows |
| executor | Run + StageContext | lazy `ExecutorFactory` |
| scheduler | Run + RunContext.factory | 状态、响应和原始 measurements |
| metrics | 完成调度的 Run | 各层派生 metrics |
| saver | Run | SQLite database artifact |
| exporter | Run | 控制台摘要 |

所有 Stage 必须显式配置。Normalization 和 Selector 逐批流式转换；直到 ReplayStore 解码时，
canonical row 才成为 `Session` 和 `Turn` 领域对象。

Normalization 将 Loader batch 切成最多 16 行、目标 4 MiB 的 Arrow 微批，随后逐源记录完成 Python 转换、tokenizer 和 PayloadStore 写入。单记录超过 16 MiB 或生成超过 128 个 Draft 时 Stage 失败；容量为 1 的队列只允许当前记录写入与下一条记录 preparation 重叠。

Run 启动前，Pipeline 完整消费 Loader、Normalization 和 Selector，并将 canonical metadata 与 PayloadRef 写入私有 Arrow IPC ReplayStore。ReplayStore seal 后 Run 才从 `preparing` 进入 `running`；单 Trial 和 sweep 使用同一准备路径，ReplayStore 不暴露给任何 Plugin。

## DatasetSource 与缓存

Coordinator、normalization 和 selector 只依赖 `DatasetSource.schema/batches/close`。文本、CSV、
JSON/JSONL、Parquet、Arrow、Hub dataset 和本地 HF dataset 都由 `hf-datasets` Loader 处理；
Excel 不受支持。

Loader 使用非 streaming 的 `datasets.load_dataset` 在 Run 启动前完成 prepare。HF Datasets
负责 fingerprint、文件锁、失败临时目录和 Arrow cache 复用；本地文件 prepare 不访问网络，
Hub 数据遵守 `HF_HUB_OFFLINE=1`。冷缓存完成后才启动 Run，数据准备时间不进入 benchmark。

准备后的 Dataset 使用 Arrow memory map，并通过 Janus 容量受限队列在一个同步 Reader 线程与
asyncio Pipeline 之间传递 RecordBatch。Loader 按 `reader_batch_rows` 和字节预算切分 batch，
附加稳定的 `__pb_source_order`。`cache_dir` 位于 Loader settings；未配置时使用平台用户缓存
目录。缓存始终启用，不实现第二套 shard、manifest、lease、LRU 或清理协议。

## Normalization 批处理

Normalization support 在固定 `NormalizationPlugin.transform` seam 后统一处理并发、token 解析和
PayloadStore 提交。Loader batch 在转成 Python 对象前切为最多 16 行、目标 4 MiB 的内部微批；
单条源记录超过 16 MiB 或生成超过 128 个 Draft 时立即失败。容量为 1 的 prepared-batch queue
允许单个 preparation worker 处理下一微批，当前微批仍按 source order 提交；任一失败或取消
都会停止 producer 并回收 worker。

Token 按“plugin 明确固定值、`usage`、顶层 token 字段、message `token_count`、tokenizer”顺序
分别解析输入与输出。Dataset 已给出合法计数时不加载 tokenizer；缺失文本在每个 prepared batch
中通过一次 `Tokenizer.encode_batch` 计算。非法、布尔或负数 token 值立即失败。

正文仍逐记录 JSON 编码，但先将 `iterencode` 的小文本片段合并，再形成不超过 64 KiB 的 bytes
chunk。`PayloadStore.append_many` 为整批连续分配 ref offset，并只做一次 flush；请求与 recorded
response 仍按 Draft 顺序写入全局 64 MiB 有界 writer queue，不物化整批正文。

## Plugin、Strategy 与 Hook

Stage Plugin 完整替换阶段实现，按 Stage 分包并由 `StageRegistry` 显式注册，不做自动扫描。

runtime、SSE、固定并发、未来 retry/backoff 都是 Executor 或 Scheduler 的内部策略，不通过
Hook 决定控制流。

Lifecycle Hook 由独立 `HookRegistry` 和 `EventDispatcher` 管理。Fact Event 默认 background，
接收最小不可变 snapshot；Interceptor Event 只能 inline，并按配置顺序传递返回 payload。
未配置 Event 时 Dispatcher 不创建任务。外部 Hook 通过 `perf_benchmark.hooks` entrypoint 或
`hooks.modules/manifests` 注册。

全局 logging 固定记录 Event 和 Hook 的 started/completed/failed，不参与 Hook Registry。

## Runtime 与性能时间

closed-loop scheduler 仅在存在 pending Turn 时创建 runtime。一个 Run 只创建一个 runtime 和
一个 `aiohttp.ClientSession`。Session 内 Turn 串行，不同 Session 由固定 worker 并发。

openai-chat runtime 固定调用 `/v1/chat/completions`，使用 streaming 和 usage。Snapshot Turn
直接流式转发完整 canonical 请求输入；recorded Turn 用数据集回答组装历史；live Turn 用上一轮
实测回答组装历史。所有正文都只存在 PayloadStore，Session/Turn、Hook、日志和 SQLite 只保留
引用或统计值。
`stream.chunk.received` 先记录 `perf_counter_ns` 和 Turn measurements，再投递 background Hook，
避免 Handler 耗时进入 TTFT、ITL 和 TPOT。

性能保护线是测试验收标准，不是生产运行时策略。生产路径只记录原始观测并通过
有界队列与 socket 反压维持资源边界；不得根据 event-loop lag、吞吐比、in-flight
占用率、server write 等待或队列满载阈值做隐式拒绝、降级、限流或自动改写。
这些阈值只存放在显式启用的性能压力测试中。

## Measurements、Metrics 与 SQLite

`measurements` 保存 runtime 与 scheduler 原始观测，`metrics` 保存派生指标。标准 metrics 覆盖
完整目录；不可观测项目使用 unavailable reason。

SQLite schema 只有 `schema_info`、`runs`、`trials`、`sessions`、`turns`、`metric_points`。
同库追加不同 Run；结构不兼容时直接失败，不迁移。单事务保存四层事实和指标，不保存请求、
响应、凭据或生命周期正文。
