# 合成数据生成

`synthetic-token` 用于按显式 token 长度分布生成可复现的独立请求或多轮会话。内容可以来自
tokenizer 词表随机 token，也可以来自 TXT 语料。

发行包内置两个可选 TXT corpus：`repository/datasets/pg1184.txt` 和
`repository/datasets/shakespeare.txt`。它们不会被默认自动使用；不配置 `corpus` 时，
reader 会从 tokenizer 的非 special token 词表随机生成内容。需要复用旧版基准语料时，
在 manifest 中显式配置对应的 `corpus.path`。

生成发生在 dataset `prepare()` 阶段：

```text
manifest + tokenizer + optional corpus
  → 流式生成 RawRecord
  → normalizer / builder
  → prepared SQLite（冻结）
  → trial 只读执行
```

因此同一 `seed`、manifest、tokenizer 指纹和依赖文件内容会得到同一 prepared dataset。修改 TXT
corpus 或 tokenizer 指纹会改变缓存 key，不会错误复用旧数据。

## Dataset 配置

独立请求：

```toml
[dataset]
path = "data/synthetic.json"
work_dir = "work/synthetic"

[dataset.reader]
kind = "synthetic-token"

[dataset.adapter]
kind = "openai-messages"

[dataset.tokenizer]
kind = "auto"
on_unmatched = "error"
```

多轮会话使用会话 workload，例如 `fixed-active-sessions` 或
`session-request-rate`；builder 会自动选择。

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
| `input_tokens` | 必填 | 独立请求输入长度；会话模式下是首轮 user prompt 长度。 |
| `output_tokens` | 必填 | 每个请求/turn 的目标输出长度。 |
| `shared_prefix_tokens` | `0` | 每个 user prompt 前的共享 token 数，不能超过可能生成的 user prompt 长度。 |
| `shared_prefix_count` | `1` | 共享前缀池大小；请求按序轮换使用。 |
| `corpus` | 无 | 配置 TXT token 来源；不配置时从 tokenizer 非 special token 词表随机选择。 |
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

发行包中的示例路径（manifest 位于 `docs/examples/assets/`）如下：

```json
{
  "corpus": {
    "path": "../../../repository/datasets/pg1184.txt",
    "chunk_chars": 65536
  }
}
```

源码工作区和 Docker 镜像使用相同布局：manifest 位于 `docs/examples/assets/`，
内置 corpus 位于项目根目录 `repository/datasets/`，上面的相对路径可以直接复用。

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

mixture 最多嵌套 4 层。`empirical` 和 generation profile 不属于当前 Explicit Synthetic
Distribution 边界；manifest 出现 `profile` 或 `conversations.source="profile"` 会显式失败。
未来从源数据学习分布的能力属于独立 Empirical Generation Plugin。

## 启动示例

配置文件启动：

```bash
perf-benchmark run --config synthetic-case.toml
```

在已有基础配置上从命令行替换为合成数据：

```bash
perf-benchmark run --config base.toml \
  --set 'dataset.path="data/synthetic.json"' \
  --set 'dataset.reader={kind="synthetic-token"}' \
  --set 'dataset.adapter={kind="openai-messages"}' \
  --set 'dataset.work_dir="work/synthetic"' \
  --set 'dataset.tokenizer={kind="auto",on_unmatched="error"}'
```

manifest 错误、缺失依赖、无可用 tokenizer token 或 tokenizer 指纹冲突都会在准备阶段
失败，不会进入 Trial 后才暴露。
