## 输入与适配

选择 HotpotQA 的 `distractor/validation`。每行保留 `context`、`question`、`answer`，并导出为 JSONL。适配器合并证据文本，按 `max_context_chars` 截断，再拼接完整问题。

Hugging Face 的 Parquet 把 `context` 存成两列数组。将 `context.title[i]` 和 `context.sentences[i]` 配成一个 `{title, sentences}` 对象，按原顺序组成 JSONL 中的 `context` 列表。
使用包含非空证据句的记录。

## 上游数据卡

[Hugging Face · hotpotqa/hotpot_qa](https://huggingface.co/datasets/hotpotqa/hotpot_qa)。
