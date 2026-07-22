# 数据适配器

适配器决定如何把源记录转换为统一请求：

- `openai-messages`
- `openai-completions`
- `openai-embeddings`
- `openai-rerank`
- `openai-audio`
- `time-replay`
- `costrict`
- `mapped-chat`
- `conversation-recipe`

协议和 adapter 必须匹配，非法组合会在配置校验阶段拒绝。
