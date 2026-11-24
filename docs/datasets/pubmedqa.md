## 输入与适配

选择 `pqa_labeled/train`，导出 JSONL。源问题和 `context.contexts` 里的摘要合并为带证据的请求，`long_answer` 用来统计参考输出。

切换至 `pqa_artificial` 或 `pqa_unlabeled` 时，修改 config 并显式填写 `max_rows`。

## 上游数据卡

[Hugging Face · qiaojin/PubMedQA](https://huggingface.co/datasets/qiaojin/PubMedQA)。
