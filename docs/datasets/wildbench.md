## 输入与适配

选择 WildBench 的 `v2/test`，保留 `conversation_input` 和 `references`。将完整 split 导出为 JSONL。

`conversation_input` 整段作为一个请求快照。含 `toxic` 或 `redacted` 标记的记录会跳过，非空的 `references.gpt-4` 用于估算参考输出。

## 上游数据卡

[Hugging Face · allenai/WildBench](https://huggingface.co/datasets/allenai/WildBench)。
