# Dataset 配置

数据准备只有一条主链：

```text
Resource Locator -> native Loader -> Arrow Record Batch -> Record Normalizer
-> Workload Builder -> Orderer -> Selector -> bounded Feed
```

用户只配置资源地址和记录语义，不配置 Reader、Hub provider、resource mode、local-only 或
revision。物理加载器由路径和实际目录布局推导。

```toml
[dataset]
path = "data/requests.jsonl"
work_dir = "work/datasets"
memory_budget_mb = 512
ingest_batch_rows = 500
ingest_batch_bytes = 12582912
prefetch_units = 256
prefetch_mb = 64
cache_policy = "reuse"

[dataset.normalizer]
kind = "openai-messages"
```

## 资源定位

`dataset.path` 只有两种语义：

- 绝对路径、`./`/`../`/`~/` 路径、带文件后缀的路径，或已经存在的相对路径：本地资源；
- 严格的 `namespace/name` 且本地不存在：Hub Dataset ID。

Hub ID 固定先尝试 HuggingFace，再尝试 ModelScope。安装了哪个官方 SDK 就使用哪个；两者
都不可用、资源不存在或加载失败时，错误会汇总每次尝试，并提示用户下载到本地后把
`dataset.path` 指向本地文件或目录。默认分支始终跟随 Hub 最新版本，每次 prepare 都重新解析
不可变 commit，并把实际 provider、commit、SDK 版本、subset 和 split 写入 provenance。

```toml
[dataset]
path = "openai/gsm8k"
subset = "main"
split = "test"
work_dir = "work/gsm8k"

[dataset.normalizer]
kind = "gsm8k"
```

未配置 subset 或 split 时，官方 SDK 只返回一个候选就自动选择；返回多个候选时必须显式
配置，不能固定猜 `train`。

## 本地加载

文件格式按 `path` 后缀自动识别：JSON、JSONL、CSV、XLSX、Parquet 和 Arrow IPC。
`format` 只用于无后缀或需要消除目录内多格式歧义的场景。`.txt` 用于 token corpus
generation，不作为通用结构化记录格式。

本地目录按以下顺序识别：

1. HuggingFace `save_to_disk` 布局：调用 `datasets.load_from_disk`；
2. Hub snapshot：先尝试 HuggingFace `datasets`，再尝试 ModelScope `MsDataset`；
3. 标准数据文件目录：递归枚举支持的文件，以有界并发读取为 Arrow batches。

官方 SDK 不适用时才进入标准格式加载器。不会把 Hub 数据重写成 JSONL。目录含多种受支持
格式且未配置 `format` 时会失败；单一格式自动选择。Loader 不按 worker 完成顺序定义语义顺序，
Orderer 先生成确定 rank，Selector 再执行，因此 `first N` 不会依赖并发时序。

## Record Normalizer

`dataset.normalizer.kind` 必须显式配置。Normalizer 只解释记录语义，与 JSONL、Parquet、
Hub streaming 等物理来源正交。

| 类别 | Normalizer kind |
|---|---|
| 通用请求 | `openai-messages`、`openai-completions`、`openai-embeddings`、`openai-rerank`、`openai-audio` |
| 公开单轮数据 | `alpaca`、`gsm8k`、`humaneval`、`longalpaca`、`longbench_v1`、`mbpp`、`math500`、`openqa`、`sharegpt-single` |
| 多轮会话 | `sharegpt-multi`、`mt-bench`、`loogle`、`openai-conversation` |
| 生产记录 | `production-trace` |

Normalizer 直接产出 canonical request；不保留一层 Adapter 空壳。Builder 省略时按 workload
capability 推导为 `independent-request` 或 `conversation-trace`。

## Tokenizer

Tokenizer 是否需要完全由组合后的 Loader、Normalizer、Selector 和 Trial capability 推导，
没有用户开关。不需要 tokenizer 的分支不会校验或打开它。

需要时按以下顺序解析：

1. 配置了 `[dataset.tokenizer] path`：使用并校验该本地路径；
2. 未配置时，以 `target.model` 为 ID，固定尝试 HuggingFace、ModelScope；
3. 离线或 Hub 失败时，在 `repository/tokenizer` 中做 verified 精确匹配；
4. 仍匹配不到时失败并要求指定本地路径。

```toml
[dataset.tokenizer]
path = "/models/tokenizer"
trust_remote_code = false
```

自部署且不是 Hub ID 的模型可以不使用 tokenizer；若当前组合确实需要，则必须配置本地路径。

## Generation

Generation 在加载之后消费 canonical 数据，不是物理格式：

- `explicit-synthetic`：不需要 dataset，以 tokenizer 生成；
- `token-corpus`：把数据集的所有文本字段（包括答案和 metadata）按记录顺序拼成 token stream，
  再按请求长度依次切片；
- `empirical`：先统计已加载数据的联合分布，再生成请求。

## 多模态

文本、图片、音频和视频在 prepare 时统一为有序 canonical content parts。相对媒体路径按源记录
所在目录解析；HTTP(S)、data URI 和本地媒体都在 prepare 时校验并写入内容寻址 Media Store。
Protocol 声明支持的媒体类型、位置、组合和上限，prepare 使用 Dataset 与 Protocol 两者中更严格
的限制。不支持的组合在目标流量开始前失败，运行事件循环不读取媒体文件。

## 有界准备与供给

| 字段 | 默认 | 语义 |
|---|---|---|
| `memory_budget_mb` | `512` | Dataset 总内存预算 |
| `ingest_batch_rows/bytes` | `500` / `12582912` | Arrow/SQLite 单批上限 |
| `prefetch_units/prefetch_mb` | `256` / `64` | 生产者队列的数量和字节双上限 |
| `cache_policy` | `reuse` | 内容寻址复用，或 `run-scoped` |
| `cache_ttl_hours` | `168` | reuse 缓存 TTL |
| `media_max_item_bytes` | `33554432` | 单媒体硬上限 |
| `media_max_aggregate_bytes` | `268435456` | 单次 prepare 媒体总上限 |

prepare 可流式读取，但正式打流前会先完成数据准备，并用独立 feed 做最长十秒的供给校准。
正式 feed 在 worker thread 中读取 SQLite、反序列化并预取；队列同时受 unit 和 byte 上限约束。
校准通过后若生产者仍落后消费者，Trial 标记为 `invalid_input_starvation`，不能把 Dataset I/O
耗时混入模型性能结果。

## 旧配置

`dataset.adapter`、`dataset.reader`、`dataset.huggingface`、tokenizer `kind=auto/local`、
`hub_priority`、`revision`、provider、resource-mode 和 local-only 均直接拒绝，不提供别名迁移。
