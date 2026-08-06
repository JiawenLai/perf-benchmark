# Target 配置

`[target]` 保存服务信息，`[target.protocol]` 绑定协议插件。

```toml
[target]
base_url = "http://127.0.0.1:8000"
model = "Qwen3-32B"
extra_headers = { X-Tenant = "benchmark" }
extra_body = { temperature = 0 }

[target.protocol]
kind = "openai-chat"
endpoint = "/v1/chat/completions"
stream = true
timeout_s = 600
```

| 字段 | 默认 | 语义 |
|---|---|---|
| `base_url` | 必填 | 服务根地址 |
| `model` | `""` | 模型名；空值只在 prepared dataset 和 exact allocation 成功后通过 `/v1/models` 解析 |
| `extra_headers` / `extra_body` | `{}` | 每个请求的附加 header/body |
| `protocol.kind` | `openai-chat` | 协议 Plugin |
| `protocol.endpoint` | 随 kind 默认 | 业务路径 |
| `protocol.stream` | `true` | 是否使用流式响应；embedding/rerank 固定为 `false` |
| `protocol.timeout_s` | `21600` | 单请求超时 |

内建 kind：`openai-chat`、`openai-completions`、`openai-embeddings`、`openai-rerank`、
`openai-audio`、`openai-multimodal`、`mindie`、`kts`、`mistral-chat`。Adapter 可产生的
input kind 必须是 Protocol 接受集合的子集，该 capability 校验在发请求前完成。

`target.middlewares` 和 `target.observers` 是有序 Plugin 列表，默认分别绑定
`request-headers, timeout` 和 `first-output`。它们通过 inline table 数组配置，并在
ComponentGraph 中按顺序冻结。

target preflight 不参与数据供给量推测。如果空 model 会导致 auto tokenizer 无法确定
input-token eligibility，Run 在本地失败并要求显式 model 或 exact tokenizer；不会为了推测
selection 而提前访问目标。

目标服务凭据只从 `PERF_TARGET_API_KEY` 读取。TOML、`--set` 和直接 CLI 均不接受
API key；运行时注入的值不写入 effective Benchmark Case、Run Provenance、SQLite 或报告。
`extra_headers` 不接受 `Authorization`、`Proxy-Authorization`、`X-API-Key` 或 `API-Key`；这些凭据名称
不能用来绕过 runtime-secret 边界。
