## 输入与适配

选择 MMLU-Pro 的 `test`。将 Parquet 导出为 JSONL 后挂载，保留 `question`、`options` 和 `answer`。

适配器把选项按 A、B、C 等字母排列，发送题面和选项。参考答案是数据集提供的字母。

## 上游数据卡

[Hugging Face · TIGER-Lab/MMLU-Pro](https://huggingface.co/datasets/TIGER-Lab/MMLU-Pro)。
