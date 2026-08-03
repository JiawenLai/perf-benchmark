# Target 配置

`[target]` 保存服务信息，`[target.protocol]` 绑定协议插件。

```toml
[target]
base_url = "http://127.0.0.1:8000"
model = "Qwen3-32B"
api_key = ""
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
| `model` | `""` | 模型名；空值会在 Run 前通过 `/v1/models` 解析 |
| `api_key` | `""` | 鉴权值，快照和诊断中脱敏 |
| `extra_headers` / `extra_body` | `{}` | 每个请求的附加 header/body |
| `protocol.kind` | `openai-chat` | 协议 Plugin |
| `protocol.endpoint` | 随 kind 默认 | 业务路径 |
| `protocol.stream` | `true` | 是否使用流式响应；embedding/rerank 固定为 `false` |
| `protocol.timeout_s` | `21600` | 单请求超时 |

`model = ""` 时，`/v1/models` discovery 只在 prepared dataset、Selection 和完整固定 Trial
allocation 成功后执行。依赖 model ID 的 auto tokenizer 不会在 prepare 时猜测 model：系统先以
`tokenizer = None` 构建 prepared facts。input-token-range/length pair eligibility 依赖 token 长度时，
只有全部 eligible unit 已携带 `input_tokens` 才继续 allocation；存在缺失值则在 target I/O 前失败，
并要求显式 model 或 exact local tokenizer。allocation 后才 discovery model 并解析 tokenizer，
manifest 会区分 prepare 时的 dataset bindings 与解析后的 effective config/tokenizer identity。

内建 kind：`openai-chat`、`openai-completions`、`openai-embeddings`、`openai-rerank`、
`openai-audio`、`openai-multimodal`、`mindie`、`kts`、`mistral-chat`。Adapter 可产生的
input kind 必须是 Protocol 接受集合的子集，该 capability 校验在发请求前完成。

`target.middlewares` 和 `target.observers` 是有序 Plugin 列表，默认分别绑定
`request-headers, timeout` 和 `first-output`。它们通过 inline table 数组配置，并在
ComponentGraph 中按顺序冻结。

可选 server diagnostics 也是 Plugin 列表：

```toml
[[target.server_diagnostics]]
kind = "prometheus-counters"
path = "/metrics"
metric_names = ["vllm:prefix_cache_hits_total", "vllm:prefix_cache_queries_total"]
on_unavailable = "warn"
max_response_mb = 8
```

Prometheus probe 会校验 HTTP 状态、media type、响应大小、指标存在性和 counter 类型。它只在
精确 allocation 成功后探测。探测成功的插件才会在每个 measured phase 前后读取 counter，Trial
diagnostics 保存 before/after/delta 和响应 hash；label 集变化、counter reset 或服务 restart 会
明确标记 unavailable。探测失败且 `on_unavailable = "warn"` 时只记录这次 probe 的明确原因，
禁用该插件的全部 Trial capture 并继续 benchmark；`on_unavailable = "error"` 则终止运行。
每个配置实例以稳定的 `kind[index]` ID（例如 `prometheus-counters[0]`）独立写入 probe 和
Trial diagnostics；重复配置同一种 kind 不会相互覆盖，一个实例不可用也不会抹掉其他实例的事实。
