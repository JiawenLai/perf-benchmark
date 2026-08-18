# 数据集加载框架能力调研

> Agent 内部调研快照，不是当前产品功能承诺。

> 调研日期：2026-08-07
>
> 项目基线：Hugging Face `datasets 5.0.0`、PyArrow `25.0.0`；ModelScope 与 DuckDB 待引入
>
> 证据范围：框架能力只使用官方文档和官方仓库源码。文中“官方文档”是公开契约；“源码观察”只描述指定版本实现；“本机观察”单独列示，不是官方 SLA。

## 1. 结论

1. **Hub 连接与本地高性能扫描是两个问题。** Hugging Face Datasets 和 ModelScope 适合处理 Hub ID、revision、subset/split、下载缓存与官方布局；PyArrow/DuckDB 更适合从已解析的本地文件批量输出 Arrow batch。
2. **官方 SDK 的 streaming 不等于高性能 SLA。** HF 有文档化的 `IterableDataset`、Arrow Table batch 和本地 mmap；ModelScope 也有 `use_streaming`，但部分 builder 不可流式化，且没有统一 Arrow batch API。两者都没有对 `10s / 460 MiB` 给出官方保证。
3. **上万个小 JSON 文件需要文件级并行，而不是单文件多线程。** HF 非 streaming 可用 `num_proc`，streaming 明确不支持 `num_proc`；PyArrow Dataset Scanner 有线程和 fragment readahead；DuckDB 可一次读取 glob/显式文件列表，并用全局 `threads` 限制执行并行度。
4. **不应依赖任一框架的隐式文件顺序。** 输入先生成确定的 `file_rank`，Loader 可无序并行，但必须保留稳定源键；逻辑顺序由后续 Orderer 显式执行，然后才能做 `first N` 等 Selector。
5. **验收集的 `messages[].content: string | array` 不是普通 schema union。** HF 5.x 可将混合子树收敛为 `Json()` 保值；PyArrow JSON 的 schema 推断不能当作该 union 的通用解决方案；DuckDB `read_json_objects` 可先保留原始 `JSON` 值，再由 batch Normalizer 解析。对该验收集，这是更稳的 fallback。

## 2. 能力矩阵

| 能力 | Hugging Face Datasets | ModelScope `MsDataset` | PyArrow | DuckDB |
|---|---|---|---|---|
| Hub ID / revision / split | 原生 | 原生，general dataset 大量复用 HF | 无 | 无 |
| 本地单文件 | builder + `data_files` | 按后缀转 HF builder | Dataset/format reader | `read_json` / `read_parquet` 等 |
| 本地目录 | 自动发现格式和 split | 本地目录交给 HF | 递归发现 | glob 或显式文件列表 |
| Hub streaming | `IterableDataset` | `use_streaming`，不是所有 builder 都支持 | 无 Hub 语义 | 无 Hub 语义 |
| Arrow batch | `.with_format("arrow").iter(...)` 输出 `pa.Table` | 只有委托 HF 的路径可继承；无统一对外契约 | `RecordBatch` / `RecordBatchReader` | `to_arrow_reader()` 输出 `RecordBatchReader` |
| 多文件并行 | 非 streaming `num_proc` | 委托 HF；streaming + `num_proc` 不支持 | `use_threads` + fragment readahead | 多文件 table function + `threads` |
| 有界批读 | streaming；非 streaming Arrow mmap | 视实际 builder，无统一内存上限 | Scanner batch/readahead 可控 | Arrow reader + `memory_limit` + spill |
| 跨文件缺列 | 可补 null，需可兼容 Features | 取决于 HF/实际 builder | `unify_schemas` | `union_by_name=true` |
| 同字段 string/array | HF 5.x `Json()` 保值 | 无 ModelScope 独立保证 | 无 JSON reader union 契约 | `read_json_objects` 保留原始 JSON |
| `save_to_disk` | `load_from_disk` 专用识别 | 要求转用 HF `load_from_disk` | 可读 Arrow 文件，但不识别 HF 状态目录 | 不识别 HF 状态目录 |
| 默认顺序可作业务契约 | 否 | 否 | 否 | 否；需显式 `ORDER BY` |

## 3. Hugging Face Datasets

### 3.1 官方文档事实

- `load_dataset` 支持 Hub dataset ID、本地目录，以及 `json/csv/parquet/arrow/text/...` builder + `data_files`。本地目录会发现支持的数据文件。[加载 API](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/src/datasets/load.py#L1497-L1662)
- `streaming=True` 不先下载和建立完整 Arrow cache，返回 `IterableDataset`。官方明确说 JSONL 等可迭代格式可流式读，普通 JSON 可能仍会完整下载。[流式指南](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/docs/source/stream.mdx#L1-L59) [API 限制](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/src/datasets/load.py#L1581-L1597)
- 本地多个压缩 JSONL 文件可通过 `data_files` glob + `streaming=True` 流式读取。[本地 streaming 示例](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/docs/source/stream.mdx#L26-L43)
- `IterableDataset.with_format("arrow").iter(batch_size=N)` 是公开 API，输出 `pyarrow.Table`，不必须逐行转 Python dict。[官方 PyArrow 指南](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/docs/source/use_with_pyarrow.mdx#L8-L61)
- 非 streaming 的 `num_proc` 用于并行下载和本地生成 Arrow dataset；`streaming=True` 与 `num_proc` 明确不兼容。[参数说明](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/src/datasets/load.py#L1595-L1600) [streaming 检查](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/src/datasets/load.py#L1680-L1691)
- 本地 Arrow cache 默认可以 memory-map，无需将整个 dataset 复制进 RAM。[内存映射](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/docs/source/about_arrow.md#L10-L45)

### 3.2 指定版本源码观察

- JSON builder 默认 `chunksize=10 MiB`，按文件、chunk 依次生成 Arrow Table；JSON array 会转成 JSON Lines，`field=` 路径会完整读取 JSON。[实现](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/src/datasets/packaged_modules/json/json.py#L43-L61) [生成循环](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/src/datasets/packaged_modules/json/json.py#L150-L304)
- 对很小的 JSON chunk，实现会将 `block_size` 接近 chunk 大小以避免并行解析问题。因此“单文件内 PyArrow 多线程”无法解决上万个一行小文件的 open/stat 开销，必须依赖文件级并行。[实现](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/src/datasets/packaged_modules/json/json.py#L249-L287)
- HF 5.x JSON builder 默认 `on_mixed_types="use_json"`。它检测同一路径的 dict/list/scalar 混合，将该子树编码为 `Json()` 字段，读出时再还原为 Python 值；这不是 Arrow union type。[JSON builder](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/src/datasets/packaged_modules/json/json.py#L43-L59) [混合类型检测](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/src/datasets/utils/json.py#L65-L104) [`Json()` 语义](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/src/datasets/features/features.py#L1188-L1251)
- `load_dataset(path)` 看到 `dataset_state.json` 会明确要求改用 `load_from_disk`。`load_from_disk` 以 `dataset_info.json + state.json` 识别 Dataset，以 `dataset_dict.json` 识别 DatasetDict。[识别逻辑](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/src/datasets/load.py#L1678-L1684) [`load_from_disk`](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/src/datasets/load.py#L1735-L1784)
- 非 streaming 多进程在指定版本的 builder 内部可按 shard 重组输出，但 HF 没有将“glob 自动发现的文件顺序”定义为用户业务顺序。需要稳定顺序时，仍应传入预先排名的显式文件列表，并保留源键。[分片实现](https://github.com/huggingface/datasets/blob/68ac1a9b35869aadb7ae29857be46f6489d6150d/src/datasets/utils/sharding.py)

### 3.3 性能边界

- 适合：Hub 发现/下载、subset/split、Parquet streaming、HF `save_to_disk`、已建立 Arrow cache 的 mmap 迭代。
- 不应直接用于证明：上万小文件 `<=10s`、`<=460 MiB`、任意嵌套 union、文件名时间戳顺序。这些都必须用实际数据校准。

## 4. ModelScope `MsDataset`

### 4.1 官方文档事实

- `MsDataset.load` 支持 ModelScope Hub、Hugging Face Hub、URL 和本地数据集；`use_streaming=True` 表示渐进迭代并返回 iterable dataset。[官方 Dataset SDK 文档](https://modelscope.cn/docs/sdk/dataset) [API 源码](https://github.com/modelscope/modelscope/blob/f0592cb67ee5bbb16ea0e31c3274ed34d8504d34/modelscope/msdatasets/ms_dataset.py#L152-L210)
- 单个本地文件明确映射 `csv/tsv/json/jsonl/parquet/txt`。[后缀表](https://github.com/modelscope/modelscope/blob/f0592cb67ee5bbb16ea0e31c3274ed34d8504d34/modelscope/utils/constant.py#L570-L579)
- ModelScope Hub snapshot 是原始仓库快照下载，支持 revision、allow/ignore pattern 和文件下载并发；它不等于 HF `save_to_disk` Arrow 目录。[快照 API](https://github.com/modelscope/modelscope/blob/f0592cb67ee5bbb16ea0e31c3274ed34d8504d34/modelscope/hub/snapshot_download.py#L115-L150)

### 4.2 指定版本源码观察

- `MsDataset` 明确由 Hugging Face Dataset 支撑。本地文件/目录路径交给 `datasets.load_dataset`；ModelScope general dataset 也通过对 HF loader 的兼容层加载。[`MsDataset`](https://github.com/modelscope/modelscope/blob/f0592cb67ee5bbb16ea0e31c3274ed34d8504d34/modelscope/msdatasets/ms_dataset.py#L51-L61) [本地分支](https://github.com/modelscope/modelscope/blob/f0592cb67ee5bbb16ea0e31c3274ed34d8504d34/modelscope/msdatasets/ms_dataset.py#L233-L304) [本地 loader](https://github.com/modelscope/modelscope/blob/f0592cb67ee5bbb16ea0e31c3274ed34d8504d34/modelscope/msdatasets/data_loader/data_loader_manager.py#L49-L91)
- general dataset 的 `use_streaming` 实际传给 HF `streaming`。旧式 `NativeIterableDataset` 支持 `stream_batch_size`，但对外 yield 的是底层 iterable 值，没有 ModelScope 自有的统一 `RecordBatch` 契约。[兼容层](https://github.com/modelscope/modelscope/blob/f0592cb67ee5bbb16ea0e31c3274ed34d8504d34/modelscope/msdatasets/utils/hf_datasets_util.py#L631-L789) [`NativeIterableDataset`](https://github.com/modelscope/modelscope/blob/f0592cb67ee5bbb16ea0e31c3274ed34d8504d34/modelscope/msdatasets/dataset_cls/dataset.py#L87-L105)
- streaming + `num_proc` 明确未实现；源码建议在 PyTorch DataLoader 使用 `num_workers > 1`。这是训练数据通路，不是本项目的 Arrow batch prepare 契约。[检查](https://github.com/modelscope/modelscope/blob/f0592cb67ee5bbb16ea0e31c3274ed34d8504d34/modelscope/msdatasets/utils/hf_datasets_util.py#L677-L688)
- 部分 legacy builder 会在 streaming 路径中拒绝非 `GeneratorBasedBuilder/ArrowBasedBuilder`，或完整读入 metadata CSV。因此 `use_streaming=True` 不能推导出对所有 ModelScope dataset 的严格有界内存。[可流式检查](https://github.com/modelscope/modelscope/blob/f0592cb67ee5bbb16ea0e31c3274ed34d8504d34/modelscope/msdatasets/download/dataset_builder.py#L366-L407) [metadata 读取](https://github.com/modelscope/modelscope/blob/f0592cb67ee5bbb16ea0e31c3274ed34d8504d34/modelscope/msdatasets/download/dataset_builder.py#L492-L524)
- ModelScope 当前官方依赖范围是 `datasets>=4.0.0,<=4.8.4`，而本项目锁定 `datasets 5.0.0`。“同时安装两个 provider”必须经过实际依赖解析和能力检查，不能假设两者永远可直接共存。[官方依赖](https://github.com/modelscope/modelscope/blob/f0592cb67ee5bbb16ea0e31c3274ed34d8504d34/requirements/datasets.txt#L1-L4)
- 旧式目录读取使用未排序的 `os.listdir`；公开 API 也没有声明目录跨文件顺序。[源码](https://github.com/modelscope/modelscope/blob/f0592cb67ee5bbb16ea0e31c3274ed34d8504d34/modelscope/msdatasets/dataset_cls/dataset.py#L24-L65)
- ModelScope 的 HF 兼容层看到 `save_to_disk` 状态目录时同样要求使用 HF `load_from_disk`。[源码](https://github.com/modelscope/modelscope/blob/f0592cb67ee5bbb16ea0e31c3274ed34d8504d34/modelscope/msdatasets/utils/hf_datasets_util.py#L672-L681)

### 4.3 性能边界

- ModelScope 应作为 Hub connector/快照下载器与兼容 loader，不应被当作一个比 HF/PyArrow 更快的独立 JSON 引擎。
- 未找到 ModelScope 官方对 JSON 解析吞吐、多文件顺序、峰值内存或统一 Arrow batch 给出 SLA。

## 5. PyArrow

### 5.1 官方文档事实

- `pyarrow.dataset.dataset(path)` 支持单文件、显式文件列表和目录；目录会递归发现。官方将 Dataset API 定位为大于内存、多文件、投影/过滤下推和并行读取的高层 API。[`dataset`](https://arrow.apache.org/docs/python/generated/pyarrow.dataset.dataset.html)
- PyArrow 25 官方源码在目录 discovery 中按 path 排序；Python `Scanner.to_batches()` 走有序 `ScanBatches()`，batch 顺序取决于 Dataset fragment 顺序。C++ 另有效率可能更高的 `ScanBatchesUnordered`，但它不是默认 Python batch iterator。[目录排序](https://github.com/apache/arrow/blob/5f9495eab06ffa3b94866380f4012c62ddf8b5ed/cpp/src/arrow/dataset/discovery.cc#L175-L213) [扫描契约](https://github.com/apache/arrow/blob/5f9495eab06ffa3b94866380f4012c62ddf8b5ed/cpp/src/arrow/dataset/scanner.h#L419-L438)
- Dataset Scanner 默认 `batch_size=131072`、`batch_readahead=16`、`fragment_readahead=4`、`use_threads=True`。文档明确说提高 readahead 可增加 I/O 利用率，也会增加 RAM；`fragment_readahead` 就是文件预读数。[`Scanner`](https://arrow.apache.org/docs/python/generated/pyarrow.dataset.Scanner.html)
- Scanner 可输出 `scan_batches()`、`to_batches()` 或 `to_reader()`。`to_table()` 会物化完整结果，官方明确要求小心使用。[`Scanner`](https://arrow.apache.org/docs/python/generated/pyarrow.dataset.Scanner.html)
- Scanner 投影可以包含 `__filename`、`__fragment_index`、`__batch_index` 和 `__last_in_fragment`，可用来保留源信息。[`Scanner.from_dataset`](https://arrow.apache.org/docs/python/generated/pyarrow.dataset.Scanner.html)
- `pyarrow.json.read_json` 会返回内存中的 Table，`ReadOptions.use_threads` 默认为 true，`block_size` 决定并行粒度与 chunk 大小。[`read_json`](https://arrow.apache.org/docs/python/generated/pyarrow.json.read_json.html) [`ReadOptions`](https://arrow.apache.org/docs/python/generated/pyarrow.json.ReadOptions.html)
- `pyarrow.json.open_json` 返回 streaming reader，但官方明确声明它**始终单线程**。[`open_json`](https://arrow.apache.org/docs/python/generated/pyarrow.json.open_json.html)
- PyArrow JSON 原生 reader 的直接输入是 line-delimited JSON。类型推断后，同一路径从 string 变成 array/object 会报 `changed from ... to ...`，显式 schema converter 也没有 UNION converter 分支。[JSON 指南](https://arrow.apache.org/docs/python/json.html) [parser 源码](https://github.com/apache/arrow/blob/5f9495eab06ffa3b94866380f4012c62ddf8b5ed/cpp/src/arrow/json/parser.cc#L916-L919) [converter 源码](https://github.com/apache/arrow/blob/5f9495eab06ffa3b94866380f4012c62ddf8b5ed/cpp/src/arrow/json/converter.cc#L279-L315)
- `pyarrow.unify_schemas` 按字段名合并 schema，可选 `permissive` 类型提升；不可合并的同名类型仍会抛 `ArrowInvalid`。[`unify_schemas`](https://arrow.apache.org/docs/python/generated/pyarrow.unify_schemas.html)

### 5.2 对本项目的含义

- Parquet/Arrow/CSV 等结构稳定的多文件数据，应优先走 Dataset Scanner，直接批量输出，避免 `.as_py()` 逐 scalar 转 Python dict。
- 不能同时依赖 `open_json` 的严格流式有界性与单文件内多线程；这两个目标在该 API 上是冲突的。
- Arrow 数据模型本身有 union type，但官方 JSON reader API 没有承诺将同一 JSON 路径的 string/array 自动建成 union。`unify_schemas` 也只处理已经成功解析的 schema，不会修复 JSON 解析期的类型冲突。
- 512 MiB 目标下不应使用 Scanner 默认 readahead；应将 batch rows 转为 byte budget，小幅调整 `batch_readahead` / `fragment_readahead`，并通过 supply calibration 找到满足 2x 供给且不超内存的值。

## 6. DuckDB

### 6.1 官方文档事实

- JSON 与 Parquet table function 都支持 glob 和显式文件列表。[`read_json`](https://duckdb.org/docs/stable/data/json/loading_json.html) [`read_parquet`](https://duckdb.org/docs/stable/data/parquet/overview.html) [多文件读取](https://duckdb.org/docs/stable/data/multiple_files/overview.html)
- DuckDB 指定版本源码对多文件 JSON scan 开放最大线程数；对单个/少量 NDJSON 还可按文件内 range 并行，多个非 NDJSON 文件则以文件为并行单位。[scheduling 源码](https://github.com/duckdb/duckdb/blob/76dd1e7d6f89f2a4c92d958b356aca0ec550ec71/extension/json/json_multi_file_info.cpp#L583-L590) [scan 源码](https://github.com/duckdb/duckdb/blob/76dd1e7d6f89f2a4c92d958b356aca0ec550ec71/extension/json/json_scan.cpp#L56-L93)
- `read_json_objects` 将每个原始 JSON object 读为单个 `json` 列，支持 `auto/unstructured/newline_delimited/array` 格式。DuckDB `JSON` 逻辑类型物理上类似 VARCHAR，但保证值是有效 JSON。[`read_json_objects`](https://duckdb.org/docs/stable/data/json/loading_json.html#loading-json) [`JSON` type](https://duckdb.org/docs/stable/data/json/json_type.html)
- typed `read_json` 可自动推断列，也可明确指定 `columns`。`sample_size`、`maximum_sample_files`、`maximum_depth`、`maximum_object_size` 和 `union_by_name` 都是公开参数。[`read_json` 参数](https://duckdb.org/docs/stable/data/json/loading_json.html#parameters)
- DuckDB 在 JSON structure 推断中遇到不兼容的嵌套类型时，会退化为通用逻辑 `JSON` 类型，而不是生成 SQL/Arrow UNION。这使 typed `read_json` 也值得作为验收集候选，但输出 schema 仍要逐字段验证。[类型合并源码](https://github.com/duckdb/duckdb/blob/76dd1e7d6f89f2a4c92d958b356aca0ec550ec71/extension/json/json_functions/json_structure.cpp#L801-L812) [JSON structure 文档](https://duckdb.org/docs/stable/data/json/json_functions.html#json-scalar-functions)
- `union_by_name=true` 合并不同文件的列名并为缺列补 `NULL`，但官方提醒它会增加内存使用。这是列 schema union，不是嵌套值的 string/array union。[合并 schema](https://duckdb.org/docs/stable/data/multiple_files/combining_schemas.html)
- Parquet reader 支持投影下推、过滤下推和 zonemap 跳过，并提供 `filename` 虚拟列。[性能特性](https://duckdb.org/docs/stable/data/parquet/overview.html#partial-reading) [`filename`](https://duckdb.org/docs/stable/data/parquet/overview.html#parameters)
- JSON/Parquet reader 在 DuckDB 的 order-preservation 文档中属于可保留插入顺序的 source，但该行为受 `preserve_insertion_order` 配置控制；不含 `ORDER BY` 的 SQL 不应被当作项目业务顺序契约。[顺序文档](https://duckdb.org/docs/stable/sql/dialect/order_preservation.html) [配置](https://duckdb.org/docs/stable/configuration/overview.html)
- `SET threads = X` 可限制执行线程；官方明确提醒过多线程可能反而降低性能。[`threads`](https://duckdb.org/docs/stable/guides/performance/how_to_tune_workloads.html#too-many-threads)
- DuckDB 支持大于内存的工作负载，blocking operator 可 spill 到 `temp_directory`；同时官方列出多 blocking operator 等仍可 OOM 的限制。[大于内存](https://duckdb.org/docs/stable/guides/performance/how_to_tune_workloads.html#larger-than-memory-workloads-out-of-core-processing)
- Python `to_arrow_reader(chunk_size)` 返回 `pyarrow.RecordBatchReader`，可以按需消费，而不调用物化完整结果的 Table API；新实现应使用该 API，不使用已弃用的 `fetch_record_batch`。[Python Arrow conversion](https://duckdb.org/docs/stable/clients/python/conversion.html#apache-arrow)

### 6.2 对本项目的含义

- 对 `swe_bench_openai_new_matched_v6` 这类“一个文件一个 JSON object + 嵌套混合类型”的数据，首选 fallback 是：

  ```sql
  SELECT json, filename
  FROM read_json_objects($explicit_file_list, format = 'unstructured');
  ```

  这条路径不在 Loader 阶段将 `messages[].content` 强制推断为单一 Arrow struct 子类型。Normalizer 再以 batch 方式将原始 JSON 收敛到 canonical Content Part。
- 为了可复现和避免 glob 顺序差异，应传入已递归发现、已分配 `file_rank` 的显式文件列表，并保留 `filename`。
- `ORDER BY` 是 blocking operator，但它在 prepare 阶段可以使用外部排序/spill；这比 Loader 为等待慢 worker 而串行输出更符合“无序并行 Loader -> Orderer -> Selector”的已确认语义。
- DuckDB 文档没有对特定的 9,600 个 JSON 文件给出并行度或吞吐保证。是否真正并行、多少线程最佳，必须用 `EXPLAIN ANALYZE`/采样 profiler 和 10 秒验收基准证明。
- `RecordBatchReader` 只说明消费端可逐批取数，不能单独证明整个 query pipeline 的峰值内存有界。对大量大 object，还需要限制单次传给 table function 的 file window。

## 7. 顺序与并行的推荐契约

### 7.1 文件发现

1. 对选定格式递归发现文件，得到 immutable Selection Scope。
2. 默认以 relative path 字典序分配 `file_rank`。
3. 仅当 Dataset Compatibility Profile 显式声明文件名时间戳解析规则时，用 `(timestamp, relative_path)` 分配 `file_rank`，不自动猜时间戳。
4. 传给框架的是显式文件列表，不把 glob/目录枚举顺序当作业务契约。

### 7.2 Loader

- 单个普通 JSON 文件不做文件级并发；单 Parquet 文件仍可由 PyArrow/DuckDB 并行扫 row group。
- 多文件目录使用框架原生并行，并行度由 CPU、平均记录字节、batch byte budget 和 512 MiB 上限自适应，不新增用户 `workers/threads` 配置。
- Loader 按 batch 完成顺序输出，不等待慢文件，但每行必须携带可恢复的稳定源键：`(file_rank, row_position)`。一 object 一文件时 `row_position=0`。
- 不使用 Python 逐行 dict 线程池作为默认底盘；优先使用 HF multiprocessing、PyArrow Scanner 或 DuckDB vectorized execution。

### 7.3 Orderer 与 Selector

```text
unordered batch Loader
        -> batch Normalizer
        -> Orderer
        -> Selector
        -> Prepared Dataset
```

- 默认 Orderer：`(file_rank, row_position)`。
- 时间戳 Profile Orderer：`(timestamp, relative_path, row_position)`。
- `first N`、per-group quota 等 Selector 只消费已排序逻辑流，不使用 worker 完成顺序。
- 物理执行可合并为 Top-N、window 或外部排序，不要求先生成全量内存表。

## 8. 布局识别与推荐路由

| 输入 | 首选路径 | 失败后 |
|---|---|---|
| HF `save_to_disk` Dataset/DatasetDict | `load_from_disk(keep_in_memory=False)` -> Arrow Table batch | 布局损坏或 SDK 缺失直接报错，不当普通 Arrow 目录猜测 |
| HF/ModelScope Hub ID | HF `load_dataset(..., streaming=True)`，失败再 ModelScope | 两者失败则提示用户下载到本地并指定路径 |
| Hub 原始 snapshot 本地目录 | 先试官方 HF，再试 ModelScope | 标准文件 reader |
| 单/多 Parquet、Arrow、CSV | 官方 SDK 能直接无损批读时可用；本地快路径优先 PyArrow/DuckDB | 格式损坏立即失败 |
| 同构 JSONL/大 JSON | HF streaming 或 PyArrow/DuckDB typed batch | 解析失败立即失败，不 skip |
| 异构小 JSON 目录 | 官方 SDK 先试；无法无损加载时用 DuckDB `read_json_objects` | batch Normalizer 对原始 JSON 做 canonical 收敛 |

## 9. 本机观察（非官方保证）

对 `/Users/zcw/Downloads/sangfor/性能测试工具/swe_bench_openai_new_matched_v6/` 的 DuckDB `1.5.5` 热页缓存短测：

| 路径 | 耗时 | 峰值 RSS | 结论 |
|---|---:|---:|---|
| `read_json_objects` 仅 `count(*)` | `1.41s` | `152 MiB` | 证明文件发现/扫描快，不证明完整输出有界 |
| 一次把 9,600 文件交给 query，通过 Arrow reader 消费 | `12.28s` | `5.9 GiB` | 明确不符合 512 MiB 目标 |
| `16` 文件/window，Arrow batch `4` rows | `2.51s` | `335 MiB` | `9,600 rows / 1.91 GiB`，约 `777 MiB/s`，达到当前有界加载候选 |
| 当前项目 CLI 端到端 `stats` | `96.95s` | `623 MiB` | `9,600 units / 0 rejected`；兼容性通过，不符合 `10s / 512 MiB` |

DuckDB 三项短测未包含 hash、Normalizer、Orderer 和 Prepared Dataset write。CLI 项包含当前实现的完整 hash、加载、Normalizer、SQLite staging/prepared write 及 stats 遍历，但没有 Selector，且未控制页缓存冷热；它是当前本机回归基线，不是 Linux cgroup 验收。这些数据已经证伪“只要用 Arrow reader 就自然有界”，并支持以**字节预算驱动的有界 file window**作为实现前提。`16` 和 `4` 是本次样本值，不是硬编码默认值。

另选取一条同时含数组型 `messages[].content` 和 `tools` 的记录，通过当前 `Normalizer -> Prepared serde -> OpenAI Chat Encoder` 校验：`58` 条 message（其中 `2` 条数组 content）和 `25` 个 tool 的结构均精确保留。这是单记录端到端保值证据，不替代全量字段级对账。

## 10. 验收建议

真实验收集 `/Users/zcw/Downloads/sangfor/性能测试工具/swe_bench_openai_new_matched_v6/` 应作为本地性能/兼容性基准，但不提交仓库。自动化测试使用脱敏小 fixture 复制同样的结构冲突。

验收必须同时证明：

1. 9,600 个 JSON 文件全部被选中，没有静默丢文件、丢字段或 skip bad row。
2. `messages[].content` 的 string 和 array 形态都能无损进入 batch Normalizer。
3. cache miss 完成递归发现、并行 hash、加载、Normalizer、Orderer -> Selector，本机目标 `<=10s`。
4. Linux 8 vCPU / 16 GiB / NVMe 参考环境中 `memory.max=512 MiB`、steady `memory.current<=460 MiB`。
5. 重复运行的 Selection 与顺序完全一致，不受 worker 完成顺序影响。
6. 数据读取与打流的 10 秒 supply calibration 分开；Trial 期间目标网络 event loop 不做 dataset/media 文件 I/O。
7. 记录 provider/SDK 版本、实际 threads/processes、batch bytes、readahead、峰值 RSS、rows/s、MiB/s 和 Orderer spill 字节，不仅记录“开启了并行”。

## 11. 最终技术建议

1. 保留 HF -> ModelScope 的 Hub connector 优先级；官方 SDK 负责 repo/split/revision 语义和快照。
2. 官方 SDK 能输出无损、有界 Arrow Table batch 时直接进 batch Normalizer，不重写 `data.jsonl`，不逐行转 dict。
3. 本地标准列式文件使用 PyArrow/DuckDB 原生 Scanner；大量异构小 JSON 使用 DuckDB raw JSON batch fallback。
4. 并行是 Loader 内部能力，不增加用户开关；先以 512 MiB 字节预算约束 file window、batch 和 readahead，再以 supply calibration 调整。不将全部文件一次交给 DuckDB query。
5. Loader 无序，但稳定源键不可丢；所有顺序语义在 Orderer 显式执行，Selector 必须在其后。
6. 将“官方 SDK 可加载”、“端到端保值”、“性能/内存达标”设为三个独立验收门，任一未证明都不宣称支持。
