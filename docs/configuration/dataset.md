# Dataset 配置

数据准备是一条固定流水线，每个位置只负责一类变化：

```text
source -> Reader -> RawRecord -> Adapter -> NormalizedRequest
       -> Transform* -> Builder -> prepared SQLite
```

```toml
[dataset]
path = "data/requests.jsonl"
work_dir = "work/datasets"
memory_budget_mb = 512
ingest_batch_rows = 500
ingest_batch_bytes = 33554432
prefetch_units = 256
prefetch_mb = 64
cache_policy = "reuse"
cache_ttl_hours = 168

[dataset.reader]
kind = "jsonl"

[dataset.adapter]
kind = "openai-messages"

[[dataset.transforms]]
kind = "fixed-output-tokens"
output_tokens = 128

[dataset.builder]
kind = "independent-request"
```

## Reader：物理读取

`dataset.reader.kind` 支持 `json`、`jsonl`、`json-array`、`directory`、`csv`、`xlsx`、
`parquet`、`arrow`、`huggingface`、`synthetic-token`。省略 Reader 时，本地文件按后缀、
目录按路径类型严格推导；不会通过第一条数据猜测语义。`directory` 按确定性
文件名规则读取，文件索引使用临时 SQLite，不递归。

HuggingFace 数据源不配置 `path`：

```toml
[dataset]
work_dir = "work/gsm8k"
[dataset.reader]
kind = "huggingface"
[dataset.adapter]
kind = "gsm8k"
[dataset.huggingface]
dataset = "openai/gsm8k"
subset = "main"
split = "test"
revision = "0123456789abcdef"
```

`revision` 必填且应使用不可变版本。Reader 以 streaming 方式消费数据。

## Adapter：记录语义

`dataset.adapter` 必须显式配置。Reader 与 Adapter 正交：JSONL、Parquet 或 HuggingFace
都可以承载同一种记录语义。

| 类别 | Adapter kind |
|---|---|
| 通用请求 | `openai-messages`、`openai-completions`、`openai-embeddings`、`openai-rerank`、`openai-audio` |
| 公开单轮数据 | `alpaca`、`gsm8k`、`humaneval`、`longbench_v1`、`mbpp`、`math500`、`openqa`、`sharegpt-single` |
| 多轮会话 | `sharegpt-multi`、`mt-bench`、`loogle`、`openai-conversation` |

公开数据集名称直接是 Adapter Plugin，不存在公开 `recipe` 配置。

## Transform：逐记录变换

`[[dataset.transforms]]` 按 TOML 顺序执行。当前内建 `fixed-output-tokens`，将每个
请求的输出上限设为 `output_tokens`。它是请求 `max_tokens` 配置，不是 Selection 过滤条件。

## Builder：构建 workload unit

Builder kind 为 `independent-request` 或 `conversation-trace`。省略时根据 workload capability
推导：独立请求模式使用前者，会话模式使用后者。显式绑定与 workload
不兼容时在 Run 前失败。

## 运行与缓存字段

| 字段 | 默认 | 语义 |
|---|---|---|
| `path` | 非 HuggingFace 必填 | 本地文件、目录或 synthetic manifest |
| `work_dir` | 必填 | staging、prepared DB 和缓存目录 |
| `memory_budget_mb` | `512` | Dataset 管线总内存预算 |
| `ingest_batch_rows/bytes` | `500` / `33554432` | ingest 单批上限 |
| `prefetch_units/prefetch_mb` | `256` / `64` | feed 预取数量和字节上限 |
| `cache_policy` | `reuse` | 内容寻址复用，或 `run-scoped` |
| `cache_ttl_hours` | `168` | reuse 缓存 TTL |
| `max_work_db_bytes` | 空 | 工作数据库硬上限 |

`tokenizer`、`shared_prefix`、`allow_user_key_fallback` 和 `idle_gap_seconds` 只能与声明相应
capability 的 Adapter/Builder 组合。Tokenizer 在 prepare 阶段加载，不在 Trial 中下载或猜测。

### Tokenizer runtime cache

未匹配 Bundled Resource 时，可显式固定 revision 并在 prepare 阶段获取 tokenizer：

```toml
[dataset.tokenizer]
kind = "auto"
revision = "0123456789abcdef"
hub_priority = ["modelscope", "huggingface"]
# cache_dir = "/data/resources/tokenizer"
trust_remote_code = false
```

revision 是 Hub identity，不是目录名。实现使用包含 Hub、model、请求 revision、
`trust_remote_code`、允许文件集合和 acquisition policy version 的摘要建立 cache namespace；
绝对路径、`..`、包含 `/` 的 ref 和长 revision 都不能逃逸 Runtime Artifact Cache。

下载只写入本次 attempt 拥有的临时目录。内容 fingerprint 和 resource manifest 写完后，完整
generation 才原子发布；校验失败的旧 generation 不会在 acquire 路径中被递归删除。cache reuse
会同时验证完整 policy identity 和目录 fingerprint。Hub 不可用或校验失败时，错误包含
Hub、cache identity 摘要、精确 stage 和异常类型；原始 repo/revision、SDK 异常文本、
tokenizer 内容及内部 cache 路径不会回显。

Reader、Adapter、Transform 和 Builder 全部逐条/分批处理。Prepared dataset 是完整
source 的原子、指纹化磁盘产物；选取前不会把全量数据转成 list 或 DataFrame。
