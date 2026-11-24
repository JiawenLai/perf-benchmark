## 输入与适配

从 Hub 的 Parquet 导出版本下载 `qasper/validation` 并转为 JSONL。适配器把一篇论文展开成多个独立问答请求，标题、摘要、正文按 `max_context_chars` 截断后拼接问题。

导出时保留章节名为文本且章节与正文列表一一对应的论文。

当前 Datasets 已停止执行上游 `qasper.py`。可用该库的 `revision="refs/convert/parquet"` 读取 Parquet 版本。

## 上游数据卡

[Hugging Face · allenai/qasper](https://huggingface.co/datasets/allenai/qasper)。
