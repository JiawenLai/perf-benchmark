# 数据集批次预读方案调研

调研日期：2026-09-24。范围是离线 `dataset generate` 以及压测准备阶段的 Loader → Normalization；不涉及请求发送阶段的 ready window。

## 当前接口

`HFDatasetsLoader` 使用 `datasets.Dataset.with_format("arrow").iter(batch_size=...)` 产生 Arrow 表；公共 `LoaderHost` 每次 `await asyncio.to_thread(next, iterator, ...)` 取一个 `RecordBatch`，`NormalizationHost` 等待当前批归一化完成后才请求下一批。`dataset generate` 的 `RowsWriter` 在行数达到 128 时同步写入 Parquet。生成完成后，离线命令重新读取生成包并进行画像。这些是不同的串行边界。

对应实现：`perf_benchmark/plugins/loader/hf_datasets/__init__.py`、`perf_benchmark/pipeline/preparation/datasets.py`、`perf_benchmark/pipeline/preparation/streaming.py`、`perf_benchmark/corpus/common.py`、`perf_benchmark/corpus/service.py`。

## 可复用方案

| 方案 | 已有能力 | 对当前路径的适配结论 |
| --- | --- | --- |
| Hugging Face `Dataset.iter()` | 当前锁定的 `datasets==5.0.1` 接口只有 `batch_size`、`drop_last_batch`，逐批遍历已准备好的 Arrow 数据；没有预读参数。[5.0.1 源码](https://github.com/huggingface/datasets/blob/5.0.1/src/datasets/arrow_dataset.py) | 不能通过给现有 `iter()` 加一个开关实现跨阶段预读。HF 数据准备阶段的多进程构建也不是 Loader → Normalization 双缓冲。 |
| PyArrow Dataset Scanner | 已有直接依赖 `pyarrow==25.0.1`。`to_batches()` 支持 `batch_readahead`、`fragment_readahead` 和 `use_threads`；官方说明预读可能增加 RAM，且并非所有文件格式都适用。[PyArrow API](https://arrow.apache.org/docs/python/generated/pyarrow.dataset.Dataset.html#pyarrow.dataset.Dataset.to_batches) | 适合针对本地 Parquet 等文件做专用 Loader 实验。它扫描文件，不能直接作用于当前 HF `Dataset.iter()`；改入口要重新验证 schema、split、排序和缓存语义。文件内部预读也不等于已证明与 Normalization 重叠。 |
| Python `asyncio` | 标准库 `Queue(maxsize=1)` 能限制等待中的批次数；`create_task()` 可运行一个在途读取任务。[Queue 文档](https://docs.python.org/3/library/asyncio-queue.html)、[Task 文档](https://docs.python.org/3/library/asyncio-task.html) | 不需要新 SDK。若只需一个在途批次，单个受所有权管理的 Task 比生产者队列更窄。当前项目规则明确不增加预取队列；任何跨阶段预读都应先以测量证明需要，并同步审视规则和资源生命周期。 |
| AnyIO memory object stream | `create_memory_object_stream(1)` 提供有界异步通道。[AnyIO 文档](https://anyio.readthedocs.io/en/stable/streams.html#memory-object-streams) | `anyio` 当前仅为传递依赖。通道仍须自行实现读取任务、关闭、异常与取消转交；为一个在途批次引入直接依赖和通道层没有明显收益。 |
| aiostream | `stream.map(..., ordered=True, task_limit=...)` 可有界并发执行异步映射。[aiostream 文档](https://aiostream.readthedocs.io/en/latest/operators.html#aiostream.stream.map) | 当前未依赖。并发映射 Normalization 会触碰共享 BlobStore、source order 和错误定位；若仅映射读取，仍需自定义交接。不是可直接替换的预读 SDK。 |

## 判断和验证

目前没有“保留现有 HF Loader 契约、只加一个 SDK 参数”就能实现跨阶段双缓冲的方案。优先复用现有 `asyncio` 和 PyArrow：先用 `benchmarks/preparation.py` 在缓存命中/未命中、相同数据和 `batch_rows` 下测 `read_s`、`normalization_s`、`total_s`、峰值 RSS；若读取占比足够高，再做公共 Loader 交接处**最多一个在途批次**的隔离对照。PyArrow Scanner 仅作为本地文件 Loader 的另一项独立实验。

评估需保持批次和 `source_order` 稳定，覆盖读取异常、取消后等待线程退出、关闭时不访问已释放的数据源，以及归一化结果逐行一致。理论上每批从 `R + N` 变成至多接近 `max(R, N)`，端到端收益还受 Loader 打开、Selector、计划解码和离线画像耗时限制。不能用各阶段活动时间相加代替墙钟时间。

`dataset generate` 暂不因双缓冲引入并发写入：现有 [生成性能记录](corpus-generation-performance.md)显示纯生成与完整生成加画像耗时差异明显，应先定位完整命令的瓶颈。PyArrow `ParquetWriter` 已提供增量写入，无需自建文件格式。[PyArrow ParquetWriter API](https://arrow.apache.org/docs/python/generated/pyarrow.parquet.ParquetWriter.html)
