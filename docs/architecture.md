# 八阶段 LLM 基准内核

## 固定数据流

```text
loader -> normalization -> selector -> PreparedCorpus
                                      -> scheduler -> executor
                                                   -> metrics -> saver -> exporter
```

八个 Stage Plugin 都必须显式配置。它们的职责是：

| Stage | 责任 |
| --- | --- |
| loader | 按 `batch_rows` 读取 raw Arrow batch，并追加稳定的 `source_order` |
| normalization | 定义 Session 与 Turn 顺序语义，将正文追加到 BlobStore，输出 normalized metadata |
| selector | 全量处理轻量 metadata，完成排序、过滤、limit 和最终 ordinal |
| executor | 构造并发送协议请求，记录 transport 事实 |
| scheduler | admission、并发、worker 和容量为并发数的 ready window |
| metrics | 公式、聚合以及 DuckDB memory/temp 设置 |
| saver | 增量写入唯一持久化 SQLite artifact |
| exporter | 只通过 `ResultReader` 读取结果 |

## Preparation

Loader 不理解 Session、Turn 或 `created_at`，也不排序。同步 Dataset reader 每次通过一次
`asyncio.to_thread` 拉取一个 HF batch；没有跨 batch 的 loader 队列或字节预算拆批。

Normalization 每次在线程中处理一个 batch。它逐条构造请求正文并直接调用
`BlobStore.append(bytes)`，Arrow 输出只保存 offset/length 和 token、时间等 metadata：

- `NORMALIZED_SCHEMA` 包含 `session_id`、`turn_order_key`、`created_at` 和 PayloadRef 字段；
- ShareGPT 将对话 list 下标映射到 `turn_order_key`；
- OpenAI Messages 在 multi-turn 模式下用 `token_name` 分组，并把 `created` 映射为微秒排序键。

Selector 负责真正执行排序和选择。`token-length` 按完整 Session 过滤；`created-turns` 按
`(created_at, source_order)` 精确选择 N 个 Turn，并要求每个入选 Session 都是从 Turn 0
开始的前缀。Selector 输出 `SELECTED_SCHEMA`，其中 Session 连续且最终 ordinal 已生成。

Coordinator 完整消费 normalized metadata 后才调用 Selector。metadata 允许随 Turn 数线性增长，
因为它不含正文。选择完成后 normalized batches 立即释放，只保留 selected batches。

## BlobStore 与 PreparedCorpus

BlobStore 是一次性 append-only 临时存储：

```text
append(bytes) -> PayloadRef(offset, length)
seal()         -> flush + read-only mmap
view(ref)      -> memoryview
close()        -> close mmap and temporary file
```

它没有异步 writer、response writer、temporary writer、per-session release、分块协议或 `fsync`。
文件数量不是外部契约；当前实现使用系统临时文件。请求和 recorded response 可以位于同一 blob。

`PreparedCorpus` 是 preparation 的公开边界，持有 sealed BlobStore 和 selected metadata batches。
每个 sweep Trial 从相同 batches 重新解码 Session，不重新 load、normalize 或复制正文。
`SessionDecoder` 只校验 selector 已保证的连续性和 ordinal。正常、取消和失败路径都由
Coordinator/PreparedCorpus 统一关闭临时资源。

## 执行内存与多轮历史

Scheduler 保留容量为并发数 C 的 ready window；最多同时存在 C 个 active request 和 C 个
ready request，因此发送工作集约为 `2 × C × request body`。没有更前置的正文预取层，也没有
每请求 payload 读取队列。

Executor 将 BlobStore 的 mmap slice 直接放入 `PreparedBody.segments`，由 HTTP socket 反压发送，
不会先拼成一个完整 Python `bytes`。recorded continuation 从 BlobStore 读取；live continuation
只保存在当前 Session 执行的私有字典中，Session 成功、失败或取消后立即清空。

`Turn` 不保存 response body 或 response PayloadRef。`TurnExecutionResult` 只返回可选的 live
continuation bytes 和 `output_chars`。snapshot/live 请求组装都在后台 worker thread 中完成，
不会与正在收流的 event loop 竞争同步 JSON 工作。

## 请求接收与后台解析

`HttpResponse.chunks()` 在 aiohttp 交出每段原始 bytes 后立即创建
`ReceivedChunk(data, received_ns)`。时间戳使用 `perf_counter_ns()`，早于 SSE framing、JSON、Hook、
Metrics 和数据库操作。

每个 Trial 的 openai-chat runtime 创建私有 `StreamDecoderPool`：线程数为
`min(concurrency, cpu_count)`，请求按 round-robin 固定到一个 shard，同一请求严格有序。event loop
只读取 `ReceivedChunk` 并执行有界 `put_nowait`；总 pending chunk 上限为 `2 × C`。后台线程增量完成
SSE/JSON 解析、usage、continuation 和 stream sample 构造。队列满时立即取消 Run 并将测量判为
invalid，不等待也不丢核心 Measurement。

每个 Turn 的 `StreamTrace` 先暂存在 Metrics collector，Turn 终态时与不可变标量快照合并，只向
Metrics writer 提交一次。DuckDB owner thread 在同一事务写 raw Turn 和 stream samples；event loop
不执行 deepcopy、JSON serialization、指标公式或数据库语句。`request.started`、首输出与 usage Hook
在网络测量结束后按原始 `at_ns` 分发。逐 chunk Hook 已删除。

## 结果与可观测性

Session/Turn、Hook、日志和 SQLite 都不保存请求或响应正文。Runtime/transport 记录原始事实，
Metrics 定义公式和聚合语义。SQLite 是唯一用户可见持久化 artifact；schema 不兼容时直接失败，
不执行 migration。
