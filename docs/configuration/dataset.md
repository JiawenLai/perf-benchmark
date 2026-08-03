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
hub_priority = ["modelscope", "huggingface"]
# cache_dir = "/data/resources/datasets"
```

`revision` 是必填的 `requested_revision`。prepare 先通过 Hub metadata 把它解析为不可变
`resolved_revision`，再逐条读取并原子物化为本地 JSONL runtime cache；后续 Reader 只逐条
消费已校验的本地缓存。HuggingFace 使用 repository metadata 的 SHA；ModelScope 只有返回
commit ID/SHA 证据时才可下载，不能把 `master` 等请求别名直接当作 `resolved_revision`。

远端资源不随 wheel、Docker 或 Helm 制品预下载。prepare 会先访问 Hub metadata 建立不可变
identity，只有匹配的本地 generation 不存在或内容校验失败时才下载。默认顺序始终是
ModelScope、HuggingFace，不能根据 IP、语言或时区猜测地域。可通过
`hub_priority` 显式覆盖顺序。缓存根目录优先使用配置的 `cache_dir`，其次使用
`PERF_RESOURCE_CACHE`，容器和 Helm 默认挂载 `/data/resources`。resource manifest 记录配置的
Hub Priority Policy、实际 Hub、repository、subset/split、许可证、`requested_revision`、
`resolved_revision`、内容 SHA-256 和 acquisition policy version；复用时重新计算内容 SHA-256。
任一 Hub 无法解析、下载或校验时会继续下一个，
全部失败则错误为每个 Hub 列出脱敏 repository/requested-revision identity、精确 stage 和异常类型。
这些 Hub 调用属于准备流量，可以发生在固定负载 cardinality 校验之前；model discovery、
`/metrics` 等 server diagnostics、benchmark protocol 和 MySQL connectivity 调用只会在
prepared dataset、Selection 和全部固定 Trial allocation 成功后发生。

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
capability 的 Adapter/Builder 组合。Tokenizer 通常在 prepare 阶段加载，不在 Trial 中猜测。
但 `target.model` 为空且 tokenizer 为 `auto` 时，系统先在未加载 tokenizer 的情况下构建
prepared facts。若 input-token-range 或 length pair 使 eligibility 依赖 token 长度，系统随后检查
每个 eligible unit 的 `input_tokens`：源数据已为所有 unit 提供该事实时可直接完成 allocation；
存在缺失值时则在任何 target I/O 前本地失败，并要求显式配置准确的 target model，或改用已固定
路径和 fingerprint 的 exact local tokenizer。

精确 allocation 成功后才 discovery model 并解析 auto tokenizer。解析后的 tokenizer 身份会进入
最终 effective config 和请求 payload；prepared dataset manifest/ComponentGraph 的 dataset binding
仍准确表示 prepare 时实际未使用 tokenizer。eligibility 不依赖 token 长度时不执行上述完整性门禁。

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

revision 是 `requested_revision`，不是目录名。prepare 先从 Hub metadata 得到不可变
`resolved_revision`，再使用包含 Hub、model、两种 revision、`trust_remote_code`、允许文件集合
和 acquisition policy version 的摘要建立 cache namespace；
绝对路径、`..`、包含 `/` 的 ref 和长 revision 都不能逃逸 Runtime Artifact Cache。

下载只写入本次 attempt 拥有的临时目录。内容 fingerprint 和 resource manifest 写完后，完整
generation 才原子发布；校验失败的旧 generation 不会在 acquire 路径中被递归删除。cache reuse
会同时验证完整 policy identity 和目录 fingerprint。Hub 不可用或校验失败时，错误包含
Hub、脱敏 repository/requested-revision identity、精确 stage 和异常类型；原始 repo/revision、SDK 异常文本、
tokenizer 内容及内部 cache 路径不会回显。

Reader、Adapter、Transform 和 Builder 全部逐条/分批处理。Prepared dataset 是完整
source 的原子、指纹化磁盘产物；选取前不会把全量数据转成 list 或 DataFrame。
