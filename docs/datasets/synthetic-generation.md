# 合成数据生成

`synthetic-token` 用于按 token 长度生成可复现的独立请求或多轮会话。内容可以来自 tokenizer 词表随机 token，也可以来自 TXT 语料；长度既可直接配置概率分布，也可从已有 prepared dataset 提取 profile 后复现。

发行包内置两个可选 TXT corpus：`repository/datasets/pg1184.txt` 和
`repository/datasets/shakespeare.txt`。它们不会被默认自动使用；不配置 `corpus` 时，
reader 会从 tokenizer 的非 special token 词表随机生成内容。需要复用旧版基准语料时，
在 manifest 中显式配置对应的 `corpus.path`。

生成发生在 dataset `prepare()` 阶段：

```text
manifest + tokenizer + corpus/profile
  → 流式生成 RawRecord
  → normalizer / builder
  → prepared SQLite（冻结）
  → trial 只读执行
```

因此同一 `seed`、manifest、tokenizer 指纹和依赖文件内容会得到同一 prepared dataset。修改 TXT corpus、profile JSON 或 tokenizer 指纹会改变缓存 key，不会错误复用旧数据。

## Dataset 配置

独立请求：

```toml
[dataset]
path = "data/synthetic.json"
format = "synthetic-token"
adapter = "openai-messages"
builder = "independent"
work_dir = "work/synthetic"

[dataset.tokenizer]
kind = "auto"
on_unmatched = "error"
```

多轮会话把 `builder` 改为 `conversation`，并使用会话 workload，例如 `fixed-active-sessions` 或 `session-request-rate`。

也可以显式指定本地 tokenizer：

```toml
[dataset.tokenizer]
kind = "local"
path = "repository/tokenizer/qwen3-5"
trust_remote_code = false
```

配置层解析出的本地 tokenizer 优先于 manifest 内的 tokenizer 信息，并强制 `local_files_only=true`。自动匹配无法确认时按 `on_unmatched` 失败或告警，不会静默换用相似模型的 tokenizer。

## 独立请求 manifest

```json
{
  "count": 10000,
  "seed": 2024,
  "input_tokens": {"distribution": "uniform", "min": 512, "max": 2048},
  "output_tokens": {"distribution": "constant", "value": 256},
  "shared_prefix_tokens": 128,
  "shared_prefix_count": 4
}
```

| 字段 | 默认值 | 含义 |
|---|---:|---|
| `count` | 必填 | 独立请求数；会话模式下表示会话数。 |
| `seed` | 必填 | 所有随机选择的固定种子。 |
| `input_tokens` | 必填或来自 profile | 独立请求输入长度；会话模式下是首轮 user prompt 长度。 |
| `output_tokens` | 必填或来自 profile | 每个请求/turn 的目标输出长度。 |
| `shared_prefix_tokens` | `0` | 每个 user prompt 前的共享 token 数，不能超过可能生成的 user prompt 长度。 |
| `shared_prefix_count` | `1` | 共享前缀池大小；请求按序轮换使用。 |
| `corpus` | 无 | 配置 TXT token 来源；不配置时从 tokenizer 非 special token 词表随机选择。 |
| `profile` | 无 | 引用已有数据集生成 profile。 |
| `conversations` | 无 | 配置后生成多轮会话。 |

`usage.prompt_tokens` 使用 tokenizer 对实际生成文本重新编码后的长度。某些 tokenizer 的 decode/encode 不是严格可逆，reader 最多校正 10 次；仍不精确时记录实际长度，不伪造目标值。

## TXT 语料生成

```json
{
  "count": 5000,
  "seed": 2024,
  "input_tokens": {"distribution": "lognormal", "mean": 6.5, "sigma": 0.7, "min": 128, "max": 4096},
  "output_tokens": {"distribution": "poisson", "lambda": 256, "min": 32, "max": 1024},
  "corpus": {
    "path": "corpus.txt",
    "chunk_chars": 65536
  }
}
```

`corpus.path` 相对 manifest 所在目录解析。文件按 `chunk_chars` 有界分块读取、tokenize 并循环使用，不会把整个 TXT 或全部 token 放入内存。special token 会被过滤。

发行包中的示例路径（manifest 位于 `examples/assets/`）如下：

```json
{
  "corpus": {
    "path": "../../repository/datasets/pg1184.txt",
    "chunk_chars": 65536
  }
}
```

源码工作区运行时，可将路径改为 `../../perf_benchmark/repository/datasets/pg1184.txt`；
Docker 镜像中的 manifest 位于 `/app/examples/assets/`，可直接使用上面的
`../../repository/...` 路径访问 `/app/repository/datasets/`。

## 多轮会话

```json
{
  "count": 1000,
  "seed": 2024,
  "input_tokens": {"distribution": "normal", "mean": 256, "stddev": 64, "min": 32, "max": 512},
  "output_tokens": {"distribution": "uniform", "min": 64, "max": 256},
  "system_prompt_tokens": {"distribution": "constant", "value": 32},
  "conversations": {
    "turns": {"distribution": "zipf", "alpha": 1.4, "min": 1, "max": 8},
    "next_turn_added_tokens": {"distribution": "poisson", "lambda": 96, "min": 16, "max": 384},
    "context": "recorded",
    "think_time_ms": 250,
    "common_prefix_tokens": {"distribution": "constant", "value": 16},
    "conversation_prefix_tokens": {"distribution": "uniform", "min": 8, "max": 32}
  }
}
```

- `input_tokens`：首轮新增 user prompt 长度；没有 `next_turn_added_tokens` 时也用于后续 turn。
- `next_turn_added_tokens`：第二轮起每轮新增的 user prompt 长度，可放在顶层或 `conversations` 内，后者优先。
- `system_prompt_tokens`：每条会话的 system prompt 长度，可为 0。
- `turns`：每条会话的 turn 数。
- `context = "recorded"`：每个 turn 的 messages 带上 system 和已有历史，prompt token 统计包含历史。
- `context = "incremental"`：每个 turn 只提供本轮增量；如有 system，仅首轮携带。
- `think_time_ms`：生成历史时间戳中相邻 turn 的间隔，不控制 trial 的真实 think-time policy。
- `common_prefix_tokens`：本次生成全局共享的前缀长度。
- `conversation_prefix_tokens`：每条会话独立共享的前缀长度。

## 支持的整数分布

所有分布都返回整数，并受 `min`/`max` 截断。token/turn 长度默认至少为 1；`system_prompt_tokens` 允许为 0。

```json
{"distribution": "constant", "value": 128}
{"distribution": "uniform", "min": 64, "max": 256}
{"distribution": "normal", "mean": 128, "stddev": 24, "min": 32, "max": 256}
{"distribution": "lognormal", "mean": 4.5, "sigma": 0.6, "min": 16, "max": 512}
{"distribution": "poisson", "lambda": 128, "min": 16, "max": 512}
{"distribution": "zipf", "alpha": 1.3, "min": 1, "max": 16}
```

`lognormal.mean` 和 `sigma` 是对数空间参数。Zipf 的 `max - min` 不能超过 100000，避免构造无界权重表。

离散权重分布：

```json
{
  "distribution": "custom",
  "values": [
    {"value": 128, "weight": 5},
    {"value": 512, "weight": 3},
    {"value": 2048, "weight": 1}
  ]
}
```

混合分布：

```json
{
  "distribution": "mixture",
  "components": [
    {"weight": 8, "distribution": "normal", "mean": 256, "stddev": 48, "min": 64, "max": 512},
    {"weight": 2, "value": {"distribution": "uniform", "min": 1024, "max": 4096}}
  ]
}
```

`empirical` 与 `custom` 格式相同，主要由 profile 工具生成。mixture 最多嵌套 4 层。

## 从已有数据集生成 profile

先准备一个能正常 `validate` 的已有数据集配置，然后执行：

```bash
perf-benchmark profile-generation \
  --config existing-dataset.toml \
  --output profiles/support-chat.json \
  --max-samples 100000 \
  --max-shapes 10000
```

配置中已有 `[dataset.tokenizer]` 时会直接使用。否则可显式提供：

```bash
perf-benchmark profile-generation \
  --config existing-dataset.toml \
  --output profiles/support-chat.json \
  --tokenizer-path repository/tokenizer/qwen3-5
```

命令会：

1. 按原配置构建 run-scoped prepared SQLite；
2. 以只读 cursor 流式扫描 unit/turn；
3. 用有界 reservoir 提取 input/output、turn 数、system prompt 和下一轮新增 token 分布；
4. 最多保存 `max_shapes` 个联合会话 shape；
5. 原子写入 profile JSON，并释放临时 prepared DB。

不会把全量 token 长度或全量会话加载进 Python list。profile 中记录源 URI/hash、tokenizer 名称/版本/指纹、样本总数和有界经验分布。

## 使用 profile 生成

独立请求只需引用 profile；manifest 中显式字段优先于 profile 分布：

```json
{
  "count": 10000,
  "seed": 2024,
  "profile": {"path": "profiles/requests.json"},
  "output_tokens": {"distribution": "constant", "value": 256}
}
```

多轮会话使用联合 shape，保留同一会话内轮数、累计 input、每轮 output、system prompt 和新增 input 的相关关系：

```json
{
  "count": 2000,
  "seed": 2024,
  "profile": {"path": "profiles/support-chat.json"},
  "conversations": {
    "source": "profile",
    "context": "recorded"
  }
}
```

可在 manifest 或 `conversations` 中显式覆盖 `input_tokens`、`output_tokens`、`system_prompt_tokens`、`next_turn_added_tokens`、`turns`。一旦覆盖，受影响字段按新分布生成；未覆盖时保留 profile shape。profile 记录了 tokenizer 指纹且当前配置也有指纹时，两者不一致会直接失败。

## 启动示例

配置文件启动：

```bash
perf-benchmark validate --config synthetic-case.toml
perf-benchmark run --config synthetic-case.toml
```

在已有基础配置上从命令行替换为合成数据：

```bash
perf-benchmark run --config base.toml \
  --set 'dataset.path="data/synthetic.json"' \
  --set 'dataset.format="synthetic-token"' \
  --set 'dataset.adapter="openai-messages"' \
  --set 'dataset.builder="independent"' \
  --set 'dataset.work_dir="work/synthetic"' \
  --set 'dataset.tokenizer={kind="auto",on_unmatched="error"}'
```

推荐先 `validate`，再运行。manifest 错误、缺失依赖、无可用 tokenizer token、profile schema 不兼容或 tokenizer 指纹冲突都会在准备阶段失败，不会进入 trial 后才暴露。
