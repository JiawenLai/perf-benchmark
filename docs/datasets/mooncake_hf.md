## 输入与适配

使用 `trace-commons/agent-traces`，将选定的 split 转为 JSONL，保留 `session_id` 与 `messages`。适配器在每个 assistant 步骤前重放完整已记录的前缀，同一会话的请求串行发送。

## 上游数据卡

[Hugging Face · trace-commons/agent-traces](https://huggingface.co/datasets/trace-commons/agent-traces)。
