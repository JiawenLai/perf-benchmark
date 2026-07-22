# Target 配置

`[target]` 决定请求发往哪个服务、使用哪个协议客户端，以及如何补充鉴权头和请求体参数。

```toml
[target]
base_url = "http://127.0.0.1:8000"
endpoint = "/v1/chat/completions"
model = "your-model"
protocol = "openai-chat"
api_key = ""
stream = true
timeout_s = 21600
extra_headers = { X-Tenant = "benchmark" }
extra_body = { temperature = 0, ignore_eos = false }
```

## 字段

| 字段 | 类型 | 必填/默认值 | 作用和效果 |
|---|---|---|---|
| `base_url` | 字符串 | 必填 | 服务根地址，例如 `http://host:8000`。程序会用它进行模型预检并发送请求。 |
| `model` | 字符串 | `""` | 发给服务的模型名。空字符串时，Run 启动前调用 `/v1/models`，选择返回的第一个模型并将其冻结到本次有效配置中。生产压测建议显式填写，避免服务模型列表变化。 |
| `protocol` | 枚举 | `openai-chat` | 选择请求编码、响应解析和指标提取实现。它必须与 `dataset.adapter` 匹配。 |
| `endpoint` | 字符串 | `/v1/chat/completions` | 拼接到 `base_url` 的业务接口路径。默认值只适合 chat；使用 completion、embedding、rerank 或 audio 时通常必须改成对应路径。 |
| `api_key` | 字符串 | `""` | API 密钥。用于协议客户端的鉴权；打印/保存有效配置时会脱敏。 |
| `stream` | 布尔 | `true` | 是否请求流式响应。流式响应可计算 TTFT、ITL、TPOT 等流式时序指标；向量协议禁止开启。 |
| `timeout_s` | 正数 | `21600` | 单请求 HTTP 超时秒数。超时会按失败请求进入 workload 的错误处理；不是整个 trial 的时长。 |
| `extra_headers` | 字符串键值表 | `{}` | 给每个请求增加或覆盖额外 HTTP Header，适合租户、路由和自定义鉴权信息。配置快照中所有值都会脱敏。 |
| `extra_body` | TOML 键值表 | `{}` | 合并进每个请求的 JSON body，适合 `temperature`、`top_p`、服务私有参数等。字段冲突时会影响最终请求体，应避免覆盖 adapter 生成的核心输入字段。 |

## `protocol` 取值与 adapter 配合

| `protocol` | 可用 `dataset.adapter` | 常见 endpoint | 说明 |
|---|---|---|---|
| `openai-chat` | `openai-messages`、`mapped-chat`、`conversation-recipe`、`costrict`、`time-replay` | `/v1/chat/completions` | OpenAI Chat Completions 兼容接口 |
| `openai-completions` | `openai-completions`、`time-replay` | `/v1/completions` | 文本 completions 接口 |
| `openai-embeddings` | `openai-embeddings` | `/v1/embeddings` | embedding 向量接口；必须 `stream = false` |
| `openai-rerank` | `openai-rerank` | 由服务决定 | rerank 接口；必须 `stream = false` |
| `openai-audio` | `openai-audio` | 由服务决定 | OpenAI 风格音频接口 |
| `mindie` | `openai-messages`、`mapped-chat`、`conversation-recipe` | 由部署决定 | MindIE chat 响应适配 |
| `kts` | `openai-messages`、`mapped-chat`、`conversation-recipe` | 由部署决定 | KTS chat 响应适配 |
| `mistral-chat` | `openai-messages`、`mapped-chat`、`conversation-recipe` | 由部署决定 | Mistral chat 响应适配 |
| `openai-multimodal` | `openai-messages`、`mapped-chat`、`conversation-recipe` | `/v1/chat/completions` | OpenAI 风格多模态 chat |

endpoint 只是路径配置，程序不会根据 `protocol` 自动替换默认值。

## 常见配置

### OpenAI Chat 兼容服务

```toml
[target]
base_url = "http://10.0.0.8:8000"
protocol = "openai-chat"
endpoint = "/v1/chat/completions"
model = "Qwen3-32B"
api_key = "token"
stream = true
timeout_s = 600
```

### Embeddings

```toml
[target]
base_url = "http://10.0.0.8:8000"
protocol = "openai-embeddings"
endpoint = "/v1/embeddings"
model = "bge-m3"
stream = false
```

### 添加服务私有参数

```toml
[target]
base_url = "http://10.0.0.8:8000"
model = "your-model"
extra_headers = { X-Route = "gpu-pool-a" }
extra_body = { temperature = 0, top_p = 1, ignore_eos = true }
```

`timeout_s` 过小会把服务端排队或长输出误判为超时；过大则会延长故障情况下的失败收敛时间。它应略高于预期最慢请求，而不是直接照搬默认的 6 小时。
