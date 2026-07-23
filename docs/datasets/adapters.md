# 数据适配器

适配器决定如何把源记录转换为统一请求：

- `openai-messages`
- `openai-completions`
- `openai-embeddings`
- `openai-rerank`
- `openai-audio`
- `time-replay`
- `mapped-chat`
- `conversation-recipe`

协议和 adapter 必须匹配，非法组合会在配置校验阶段拒绝。

新增 adapter 的注册点、协议约束和测试要求见[开发者扩展指南](extending.md)。
