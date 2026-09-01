# 八阶段 LLM 基准内核

## 固定数据流

| Stage | 输入 | 输出与责任 |
| --- | --- | --- |
| loader | 配置的 dataset | 有界 raw Arrow RecordBatch stream |
| normalization | raw Arrow stream | 只含 PayloadRef 与 metadata 的 canonical Arrow stream |
| selector | canonical Arrow stream | 过滤并排序后的 canonical Arrow stream |
| executor | Run + StageContext | lazy `ExecutorFactory` |
| scheduler | Run + RunContext.factory | 状态、响应和原始 measurements |
| metrics | 完成调度的 Run | 各层派生 metrics |
| saver | Run | SQLite database artifact |
| exporter | Run | 控制台摘要 |

所有 Stage 必须显式配置。输入三阶段保持 Arrow stream；只有 Scheduler 从可重放的
`SessionStream` 解码领域对象。

## 本地 DatasetSource 与缓存

Coordinator、normalization 和 selector 只依赖 `DatasetSource.schema/batches/close`。
DuckDB JSON、HF 本地文件和 Excel adapter 在该接口后提供 `LocalDatasetPlan`：排序文件列表、
影响内容的 settings、全局 schema 推断和 shard reader。worker、IPC shard、锁、cache key 与
source order 都不越过该边界。

本地文件默认 worker 数为：

```text
min(4, 文件数, floor(streaming.memory_limit / streaming.max_batch_bytes))
```

文件按连续区间分 shard。shard 0 一边读取、一边输出、一边写压缩 Arrow IPC；其他 shard
并行写入 Run 临时文件，随后严格按 shard 编号重放，因此文件顺序、文件内顺序和
`__pb_source_order` 在 miss、hit 与禁用缓存时一致。每个 DuckDB worker 使用独立 connection
且 `threads=1`；HF worker 使用独立 streaming iterator；Excel worker 独占 read-only workbook。

跨 Run cache 默认启用，位于平台用户缓存目录的 `perf-benchmark/datasets/v1`，采用 Zstandard
Arrow IPC 和默认 10 GiB LRU。key 只包含 loader 类型、内容相关 settings、loader implementation
revision、batch rows 以及有序源文件的绝对路径和 stat metadata。构建使用跨进程 exclusive
entry lock、唯一临时目录和完成后的原子发布；完整 entry 的读者持有 shared lock，因此同 key
可以被多个 Run 并发读取。LRU 与 `cache clear` 只在取得 non-blocking exclusive lock 后删除，
会跳过活跃 entry。没有 `complete` marker、损坏或 schema 不一致的 entry 不可命中，直接删除
重建，不迁移。

缓存会持久保存原始 dataset 正文且不加密，仅依赖用户缓存目录权限。敏感数据使用
`streaming.dataset_cache: false`；这只禁用跨 Run 持久化，并不禁用临时 shard 并发。
`streaming.dataset_cache_directory` 配置缓存父目录，`streaming.dataset_cache_max_bytes` 配置
LRU 容量。`perf-benchmark cache clear [--config CONFIG]` 只清理可再生成且当前未使用的 dataset
cache，不删除源文件、SQLite 结果或 Run artifact。远程 HF dataset、URL 和本地/远程混合输入
不进入该缓存路径。

## Normalization 批处理

Normalization support 在固定 `NormalizationPlugin.transform` seam 后统一处理并发、token 解析和
PayloadStore 提交。容量为 1 的 prepared-batch queue 允许单个 preparation worker 处理下一批，
当前批仍按 source order 提交；任一失败或取消都会停止 producer 并回收 worker。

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
