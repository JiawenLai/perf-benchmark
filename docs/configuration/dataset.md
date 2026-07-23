# Dataset 配置

`[dataset]` 控制四件事：从什么物理格式读取数据、如何把每条原始记录转换成标准请求、如何构建压测 unit，以及预处理数据如何缓存和受内存/磁盘边界约束。

```text
path + format（读取）
  → adapter + recipe（标准化）
  → builder（构建 request 或 conversation unit）
  → work_dir（保存 prepared SQLite 缓存）
```

```toml
[dataset]
path = "data.jsonl"
format = "jsonl"
adapter = "openai-messages"
builder = "independent"
work_dir = "work"
memory_budget_mb = 512
ingest_batch_rows = 500
ingest_batch_bytes = 33554432
prefetch_units = 256
prefetch_bytes = 67108864
cache_policy = "reuse"
cache_ttl_hours = 168
```

## 字段

| 字段 | 类型 | 必填/默认值 | 作用和效果 |
|---|---|---|---|
| `path` | 路径 | 必填 | 原始数据文件、目录或 manifest 的位置。具体含义由 `format` 决定。 |
| `format` | 枚举 | `jsonl` | 选择物理 reader，只决定“怎样逐条读出原始记录”，不决定记录字段语义。 |
| `adapter` | 枚举 | `openai-messages` | 选择 normalizer，把原始记录转换成统一请求模型；必须与 `target.protocol` 匹配。 |
| `recipe` | 枚举/null | `null` | `mapped-chat` 或 `conversation-recipe` 的字段映射/会话配方。其他 adapter 不能配置。 |
| `tokenizer` | 子表/null | `null` | 为 recipe 数据计算 token 数，或为 `synthetic-token` 提供本地 tokenizer。 |
| `shared_prefix` | 布尔 | `false` | 为 Loogle 会话保留共享前缀语义；只允许 `conversation-recipe + loogle`。 |
| `fixed_output_tokens` | 正整数/null | `null` | 覆盖每条标准化请求的目标输出 token 数，从而改变发送请求的输出长度上限/提示和长度统计。 |
| `builder` | `independent`/`conversation` | `independent` | 决定一个 workload unit 是单个独立请求还是一条多轮会话。它必须和 workload 类型匹配。 |
| `allow_user_key_fallback` | 布尔 | `false` | conversation builder 在没有 conversation key 时，允许按 user key 聚合会话。 |
| `idle_gap_seconds` | 非负数/null | `null` | 使用 user-key fallback 时，如果相邻记录间隔达到该阈值，就切分成新会话。省略表示同一 user key 不拆分。 |
| `work_dir` | 路径 | 必填 | 保存 prepared dataset、临时 staging 数据和缓存的目录。需要足够磁盘空间。 |
| `memory_budget_mb` | 正整数 | `512` | dataset 管线的总内存预算，用于约束 ingest、prefetch 和 SQLite cache 的组合。 |
| `ingest_batch_rows` | 正整数 | `500` | 预处理阶段每批最多累积的行数；到行数或字节任一上限就写入 staging DB。 |
| `ingest_batch_bytes` | 正整数 | `33554432`（32 MiB） | 预处理单批字节上限。调小可降低峰值内存，代价是更多 SQLite 写入。 |
| `prefetch_units` | 正整数 | `256` | 运行时从 prepared 数据库预取到 feeder 的 unit 数量上限。 |
| `prefetch_bytes` | 正整数 | `67108864`（64 MiB） | 运行时预取数据的字节上限；与 `prefetch_units` 任一先达到都会形成背压。 |
| `cache_policy` | `reuse`/`run-scoped` | `reuse` | `reuse` 按源数据和处理管线哈希复用 prepared DB；`run-scoped` 每次创建独立快照。 |
| `cache_ttl_hours` | 正整数 | `168` | `reuse` 模式下缓存过期时间。命中缓存时会更新访问时间。 |
| `max_work_db_bytes` | 正整数/null | `null` | 限制 `work_dir` 中 dataset 工作数据库的大小；构建过程或缓存整理超过边界时失败，而不是耗尽磁盘。 |

## `format`：原始数据怎样读取

| 取值 | `path` 指向 | 每条原始记录 |
|---|---|---|
| `jsonl` | JSON Lines 文件 | 每个非空行是一个 JSON 值 |
| `json-array` | 顶层为数组的 JSON 文件 | 数组的每个元素 |
| `directory` | 目录 | 按下述稳定文件名规则读取目录下 `.json`、`.jsonl`、`.csv`、`.xlsx`、`.parquet`、`.arrow` 文件 |
| `arrow` | Arrow 文件或包含 `.arrow` 的目录 | 每行一个字段字典，分批读取 |
| `huggingface` | HuggingFace JSON manifest | 以 streaming 模式读取 manifest 指定的数据集和 split |
| `synthetic-token` | 合成数据 JSON manifest | 根据 token 长度、数量、随机种子等生成请求/会话记录 |
| `csv` | 带表头的 UTF-8 CSV | 每行一个以表头为键的字典 |
| `xlsx` | Excel 工作簿 | 活动 sheet 第一行作为唯一非空表头，后续每行一个字典 |
| `parquet` | Parquet 文件或包含 `.parquet` 的目录 | 每行一个字段字典，分批读取 |

`format` 和 `adapter` 是正交的：例如 JSONL 既可以装 OpenAI messages，也可以装 recipe 数据；选了 `jsonl` 并不代表字段一定是 `messages`。

### `directory` 的稳定顺序

目录读取不会采用文件系统返回顺序，也不使用文件修改时间。排序键固定为：

1. 从文件名（不含扩展名）提取所有连续数字段，使用位数最长的一段作为数值键；时间戳命名如 `trace_20240102000000.json` 会因此按时间戳升序；
2. 有数字段的文件排在完全没有数字段的文件之前；
3. 数值键相同时按完整文件名升序；
4. 没有任何数字段时按完整文件名升序；
5. 文件内部保持其物理记录顺序，不会把多个文件的记录按行内时间戳重新做全局排序；目录不递归扫描子目录。

因此，在目录内容、文件名、文件内容和配置不变时，`selector = "first"` 每次都会选中相同的前 N 个 unit；`random-without-replacement` 在 seed 不变时也会稳定选中相同集合。新增一个排序位置更靠前的文件、修改文件名/内容或改变 seed 属于输入变化，可能改变所选数据。若要求“全目录所有记录按行内时间戳排序后取最早 N 条”，应先把数据离线归并成有序文件；`orderer = "historical-start-time"` 只对已经选中的 unit 排序，不会把 `first` 改成“全量按历史时间取前 N 条”。

## `adapter`：原始字段怎样变成请求

| 取值 | 用途 | 常见协议/约束 |
|---|---|---|
| `openai-messages` | 读取 OpenAI chat messages 风格数据 | chat 类协议；可构建独立请求 |
| `openai-completions` | 读取 prompt/completion 风格数据 | `openai-completions` |
| `openai-embeddings` | 读取 embedding 输入 | `openai-embeddings`，目标必须非流式 |
| `openai-rerank` | 读取 query/documents 风格输入 | `openai-rerank`，目标必须非流式 |
| `openai-audio` | 读取音频请求描述 | `openai-audio` |
| `time-replay` | 读取带历史创建/完成时间的请求 | chat 或 completions；常配 `historical-replay` 或历史 think time |
| `mapped-chat` | 按内置 recipe 将单轮数据字段映射成 chat | 必须配置非会话 recipe，且 builder 必须是 `independent` |
| `conversation-recipe` | 按内置 recipe 解析多轮会话 | 必须使用会话 recipe，且 builder 必须是 `conversation` |

更具体的源字段约定见 [Dataset adapters](../datasets/adapters.md) 和 [Recipes](../datasets/recipes.md)。

## Recipe 配置

`mapped-chat` 可用的 recipe：

```text
alpaca, gsm8k, humaneval, longbench_v1, mbpp, math500,
openqa, sharegpt-single
```

`conversation-recipe` 可用的 recipe：

```text
sharegpt-multi, mt-bench, loogle, openai-conversation
```

示例：

```toml
[dataset]
path = "data/sharegpt.json"
format = "json-array"
adapter = "conversation-recipe"
recipe = "sharegpt-multi"
builder = "conversation"
work_dir = "work/sharegpt"
```

`mt-bench` 还要求 workload 使用 `context = { kind = "append-actual-output" }`，因为后续 turn 必须看到模型实际生成的上一轮回答。

## Tokenizer

Tokenizer 用于 recipe adapter 的 token 计数，也用于 `synthetic-token` 精确生成指定 token 长度的文本。当前只从本地目录加载，不会在压测启动时从 HuggingFace 在线下载。

### 自动匹配内置 tokenizer

```toml
[dataset.tokenizer]
kind = "auto"
on_unmatched = "error"
```

| 字段 | 类型 | 默认值 | 作用 |
|---|---|---|---|
| `kind` | 固定值 `auto` | `auto` | 根据最终解析出的 `target.model` 匹配工具内置 tokenizer 仓库。 |
| `on_unmatched` | `error`/`warn` | `error` | 找不到匹配或匹配证据不足时直接失败，或告警并在无法匹配时关闭 token 计数。 |

自动模式在模型预检解析完成后运行。匹配成功会冻结成实际的 local tokenizer 路径、指纹、来源模型和可信度，写入本次有效配置。

内置仓库当前覆盖 DeepSeek V3/V3.1/V3.2、`DeepSeek-V4-Pro`、
`DeepSeek-V4-Flash`、GLM 5.1/5.2、Qwen 3.5 和 Kimi K2/K2.5。V4 Pro 与
V4 Flash 的 tokenizer 文件哈希完全一致，因此两个模型 ID 都明确受支持，但只打包一份
`deepseek-v4` 资源。

### 显式本地 tokenizer

```toml
[dataset.tokenizer]
kind = "local"
path = "tokenizers/qwen3"
trust_remote_code = false
fingerprint = ""
```

| 字段 | 类型 | 默认值 | 作用 |
|---|---|---|---|
| `kind` | 固定值 `local` | `local` | 显式从本地目录加载 tokenizer。 |
| `path` | 路径 | 必填 | tokenizer 文件目录；相对路径按配置文件所在目录解析。加载时强制 `local_files_only=true`。 |
| `trust_remote_code` | 布尔 | `false` | 是否允许执行该本地 tokenizer 的自定义代码；只对可信目录开启。 |
| `fingerprint` | 字符串 | `""` | 可选的目录 SHA-256 指纹。非空时必须与实际目录一致；为空时运行前计算并冻结实际指纹。 |
| `source_model` | 字符串/null | `null` | tokenizer 来源模型说明，通常由 auto 解析写入，不需要手工配置。 |
| `match_confidence` | `explicit`/`verified`/`unverified` | `explicit` | 匹配可信度记录，通常由 auto 解析写入。 |

配置 tokenizer 会增加 dataset 预处理时间，但能让 recipe 数据获得更可靠的 token 长度，并让 synthetic reader 使用最终模型对应的本地 tokenizer。`auto` 适合内置模型族；无法确认匹配时使用 `local` 明确指定，不会静默选择“看起来相近”的 tokenizer。

合成数据 manifest、文本语料、分布和已有数据集 profile 的完整用法见 [合成数据生成](../datasets/synthetic-generation.md)。

## `builder` 的效果

### 独立请求

```toml
builder = "independent"
```

每条标准化记录构成一个 workload unit；适用于 `fixed-concurrency`、`request-rate`、`historical-replay`。不同请求之间不共享上下文。

### 多轮会话

```toml
builder = "conversation"
allow_user_key_fallback = true
idle_gap_seconds = 1800
```

程序优先按显式 conversation key 分组，并按历史时间和稳定序号排序 turn。如果没有 conversation key，启用 fallback 后可按 user key 分组；配置 `idle_gap_seconds` 时，同一用户相邻请求达到该间隔会切成新会话。省略该字段时，同一 user key 的全部记录保持为一个会话，用于精确迁移旧 `per_user_replay`。适用于 `fixed-active-sessions` 和 `session-request-rate`。

## 内存和磁盘边界

配置必须满足：

```text
ingest_batch_bytes
+ prefetch_bytes
+ max(4 MiB, memory_budget_mb / 4)
<= memory_budget_mb
```

默认值约为 `32 MiB + 64 MiB + 128 MiB <= 512 MiB`。如果提高 prefetch 或 ingest 上限，也要同步检查总预算。

- 内存紧张：优先调小 `ingest_batch_bytes`、`prefetch_bytes` 和 `prefetch_units`；
- feeder 经常等待：在内存允许时提高 prefetch；
- 重复运行同一数据：使用 `cache_policy = "reuse"`；
- 每次都要隔离预处理快照：使用 `run-scoped`；
- 担心工作目录膨胀：设置 `max_work_db_bytes` 并保留合理 TTL。

`max_work_db_bytes` 是保护上限，不是自动扩容目标；设置过小会让 dataset 构建直接失败。
