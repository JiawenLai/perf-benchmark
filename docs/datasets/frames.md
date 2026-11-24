## 输入与适配

使用 Google FRAMES 的 `test.tsv`，把表格转为 JSONL 并保留大小写敏感的 `Prompt` 和 `Answer` 列。第一列序号可命名为 `Unnamed: 0`。发送 `Prompt`，用 `Answer` 统计参考输出。

## 上游数据卡

[Hugging Face · google/frames-benchmark](https://huggingface.co/datasets/google/frames-benchmark)。

上游 FRAMES 数据卡提供 824 道多跳问题，每道题需要从 2 至 15 篇维基百科文章中找信息。
