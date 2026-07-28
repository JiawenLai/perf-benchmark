# Dataset 配置

`[dataset]` 只显式配置数据源、物理格式和记录语义。请求还是会话 unit 由
`workload.kind` 决定，不再由用户配置 `builder`。

```text
path/source
  -> format / DatasetReader
  -> RawRecord
  -> adapter / RecordAdapter
  -> NormalizedRequest(ModelInput)
  -> workload-selected builder
  -> prepared SQLite snapshot
```

## 本地数据示例

```toml
[dataset]
path = "data/requests.jsonl"
format = "auto"
adapter = "openai-messages"
work_dir = "work/datasets"
memory_budget_mb = 512
ingest_batch_rows = 500
ingest_batch_bytes = 33554432
prefetch_units = 256
prefetch_mb = 64
cache_policy = "reuse"
cache_ttl_hours = 168
```

`format = "auto"` 是本地数据的推荐配置。系统按路径类型和文件后缀严格推导
Reader，不会读第一条数据猜测语义。

## 字段

| 字段 | 默认值 | 作用 |
|---|---|---|
| `path` | 普通 format 必填 | 本地文件、目录或 synthetic source specification |
| `format` | `auto` | 选择物理 Reader；插件名称是字符串 |
| `adapter` | `openai-messages` | 解释原始记录语义；插件名称是字符串 |
| `huggingface` | `null` | HuggingFace dataset/split/revision 内联配置 |
| `tokenizer` | `null` | 为公开数据 adapter 计数，或为 synthetic-token 生成文本 |
| `fixed_output_tokens` | `null` | 在 adapter 之后统一覆盖目标输出 token 数 |
| `shared_prefix` | `false` | 需要该 capability 的会话 adapter 可启用 |
| `allow_user_key_fallback` | `false` | 会话 builder 无 conversation key 时按 user key 聚合 |
| `idle_gap_seconds` | `null` | user-key fallback 中按空闲时间切分会话 |
| `work_dir` | 必填 | prepared DB、staging 和缓存目录 |
| `memory_budget_mb` | `512` | dataset 管线总内存边界 |
| `ingest_batch_rows` | `500` | ingest 批次行数上限 |
| `ingest_batch_bytes` | `33554432` | ingest 批次字节上限 |
| `prefetch_units` | `256` | 运行时预取 unit 数上限 |
| `prefetch_mb` | `64` | 运行时预取内存上限；`1 MB = 1024 × 1024 bytes` |
| `cache_policy` | `reuse` | `reuse` 复用内容寻址快照；`run-scoped` 每次独立 |
| `cache_ttl_hours` | `168` | reuse 缓存 TTL |
| `max_work_db_bytes` | `null` | dataset 工作数据库硬上限 |

## `format`：物理载体

| 名称 | source | 说明 |
|---|---|---|
| `auto` | 本地文件或目录 | 目录推导为 `directory`；文件按后缀推导 |
| `json` | `.json` | 顶层 object 是一条记录，顶层 array 逐元素读取 |
| `jsonl` | `.jsonl` | 每个非空行一条 JSON 记录 |
| `directory` | 目录 | 按稳定文件名顺序读 JSON/JSONL/CSV/XLSX/Parquet/Arrow |
| `csv` | `.csv` | UTF-8 表头字典 |
| `xlsx` | `.xlsx` | read-only 行迭代 |
| `parquet` | `.parquet` | PyArrow 分批读取 |
| `arrow` | `.arrow` | Arrow IPC 分批读取 |
| `huggingface` | `[dataset.huggingface]` | `datasets.load_dataset(..., streaming=True)` |
| `synthetic-token` | JSON source specification | prepare 阶段有界生成后冻结 |

`.json` 不再要求用户区分 object 和 array format。`json-array` 只作为旧配置兼容名保留。

### 目录的稳定顺序

`directory` 不使用文件系统返回顺序或 mtime。文件名中有数字时，使用位数最长的
数字段作数值键，再以完整文件名破除平局；无数字的文件按文件名排序。目录
不递归。因此 source 和配置不变时，`selector = "first"` 的前 N 条固定。注意数字段
长度不一致时，该规则不等于文件名字典序，也不等于记录内创建时间；需要“最早 N 条”时
应使用明确的时间选择策略，而不是依赖文件名自然顺序。文件名索引和排序使用临时
SQLite 外存表，内存不会随目录文件数线性增长。

## HuggingFace 数据源

HuggingFace 是可选的远程数据源，不用来读普通本地 JSON/JSONL。

```toml
[dataset]
format = "huggingface"
adapter = "gsm8k"
work_dir = "work/gsm8k"

[dataset.huggingface]
dataset = "openai/gsm8k"
subset = "main"
split = "test"
revision = "0123456789abcdef"
```

`revision` 必填，应当使用 commit SHA 或其他不可变版本。程序会在 `work_dir/sources/`
下生成内容寻址的小 descriptor，只用于复用 Reader 接口和缓存指纹。用户无需
手工编写该文件。旧的 `path = "huggingface-source.json"` 仍可在兼容边界使用。

## `adapter`：记录语义

`format` 和 `adapter` 正交。JSON、JSONL 或目录都可以承载同一种 `openai-messages`
内容；公开数据集也可以从 JSON、Parquet 或 HuggingFace 获取后使用同一 adapter。

| 名称 | 产生的 `ModelInput` | 用途 |
|---|---|---|
| `openai-messages` | chat | 顶层或 `request_body` 中的 `messages/tools/tool_choice` |
| `openai-completions` | completion | prompt/completion 请求 |
| `openai-embeddings` | embedding | embedding input |
| `openai-rerank` | rerank | query/documents |
| `openai-audio` | audio | 音频请求描述 |
| `alpaca`、`gsm8k`、`humaneval`、`longbench_v1`、`mbpp`、`math500`、`openqa`、`sharegpt-single` | chat | 公开单轮数据集 adapter |
| `sharegpt-multi`、`mt-bench`、`loogle`、`openai-conversation` | chat conversation | 公开/兼容会话 adapter |

`openai-messages` 是项目的统一数据语义，不是 OpenAI HTTP protocol 的别名。它可以与
`openai-chat`、MindIE、KTS 或 Mistral 等任何接受 chat input 的 protocol 组合。

旧的 `mapped-chat + recipe` 和 `conversation-recipe + recipe` 会在配置边界转换为直接
adapter 名，但不再是 canonical 配置。`costrict`、`code-review`、`filtered`、`jsonkv`、
`mediway`、`sale-agent`、`sznsh` 和 `time-replay` 已退役；内部 chat 数据应离线转换为
`openai-messages`，completion 数据使用 `openai-completions`。

## Builder 自动选择

- `fixed-concurrency`、`request-rate`、`historical-replay` 自动使用
  `independent-request` builder。
- `fixed-active-sessions`、`session-request-rate` 自动使用
  `conversation-trace` builder。

Adapter 通过 capability 声明支持的 unit kind。例如 `gsm8k` 不能用于会话 workload；
`sharegpt-multi` 不能用于独立请求 workload。这类组合在 Run 前失败。

## Dataset 与 protocol 的关系

两者没有名称级依赖。组装阶段只比较 capability：

```text
adapter may produce: chat | completion | embedding | rerank | audio
protocol accepts:     chat | completion | embedding | rerank | audio
```

设计约束是 adapter 的本次可能输出必须被 protocol 完整覆盖。流式支持也由
protocol capability 校验，而不是在 DatasetConfig 中维护 protocol 名称交叉表。

ComponentGraph 使用完整子集校验；adapter 声明的每一种可能输出都必须被 protocol 接受。

## Tokenizer

```toml
[dataset.tokenizer]
kind = "auto"
on_unmatched = "error"
```

或显式使用本地目录：

```toml
[dataset.tokenizer]
kind = "local"
path = "tokenizers/qwen3"
trust_remote_code = false
fingerprint = ""
```

Tokenizer 在 prepare 阶段加载，不在 trial 中下载。`auto` 无法确认匹配时按
`on_unmatched` 失败或告警，不会静默猜测相似 tokenizer。Adapter 必须声明 tokenizer
capability，否则配置会在组装阶段失败。

## Manifest 与可复现性

Dataset manifest 是系统生成的追溯事实，不是需要用户额外编写的配置。它记录
source fingerprint、reader/adapter/transform/builder 名称和版本、处理数量、reject 统计和
plugin bindings。Selection manifest 另外记录 selector/orderer、seed、选中数量、ID hash
和最终顺序。

如果数据集有 10000 条而选 1000 条：

- `selector = "first"` 稳定选 prepared `source_rank` 前 1000 条；
- `historical-earliest` 按 `(historical_start_ns, unit_id)` 选择最早 1000 条，历史时间
  不足时失败；
- `random-without-replacement` 在 source/config/seed/算法版本不变时选中集合固定；
- `orderer` 决定这 1000 条最终以什么顺序供给 workload。

## 内存和磁盘边界

配置必须满足：

```text
ingest_batch_bytes
+ prefetch_mb × 1 MiB
+ max(4 MiB, memory_budget_mb / 4)
<= memory_budget_mb
```

Reader、adapter、builder、profile 和 cursor 都必须逐条或分批工作，不得为了方便将全量
数据转为 list/DataFrame。
