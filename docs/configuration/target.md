# Target 配置

```toml
[target]
base_url = "http://127.0.0.1:8000"
endpoint = "/v1/chat/completions"
model = "your-model"
protocol = "openai-chat"
api_key = ""
stream = true
timeout_s = 21600
extra_headers = {}
extra_body = {}
```

`protocol` 支持：`openai-chat`、`openai-completions`、`openai-embeddings`、`openai-rerank`、`mindie`、`kts`、`mistral-chat`、`openai-multimodal`、`openai-audio`。

向量协议 `openai-embeddings` 和 `openai-rerank` 不支持流式响应。省略 `model` 时，Run 启动前会调用 `/v1/models` 并冻结第一个返回的模型。
