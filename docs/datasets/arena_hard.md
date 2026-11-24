## 输入与适配

使用 Arena-Hard-Auto-v0.1 的 `train` 数据。保留 `question_id` 和 `turns`，将对应 split 导出为 JSONL。

`turns[0].content` 成为单轮 user，`question_id` 标识请求。即使源数据有多条消息，该场景仍以第一条提问发压。

## 上游数据卡

[Hugging Face · lmarena-ai/arena-hard-auto-v0.1](https://huggingface.co/datasets/lmarena-ai/arena-hard-auto-v0.1)。
