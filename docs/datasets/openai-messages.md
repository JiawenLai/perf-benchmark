## 输入与适配

准备 JSONL，每行用 `id` 标识会话，用 `messages` 保存 OpenAI Chat 格式。多轮场景从原始 assistant 回复续接完整历史，也可携带符合协议的工具定义。

```json
{"id":"chat-1","messages":[{"role":"user","content":"你好"},{"role":"assistant","content":"你好！"}]}
```
