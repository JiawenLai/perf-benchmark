## 输入与适配

将 CodeFeedback-Filtered-Instruction 的 `default/train` 导出为 JSONL。`query` 是请求，`answer` 作为参考回答，`lang` 可以用来筛选语言。全量读取时设置合适的 `max_rows` 并省略语种过滤。

导出时保留 `query` 和 `answer` 都有非空文本的记录。

## 上游数据卡

[Hugging Face · m-a-p/CodeFeedback-Filtered-Instruction](https://huggingface.co/datasets/m-a-p/CodeFeedback-Filtered-Instruction)。
