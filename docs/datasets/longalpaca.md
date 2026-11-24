## 输入与适配

使用 LongAlpaca-12k，导出包含 `instruction`、`input` 和 `output` 的 JSONL。适配器合并前两者作为单轮输入，`output` 作为参考输出。

用 ModelScope 的 CSV 时先转换为 JSONL，保留指令和输出均非空的记录。

## 上游数据卡

[Hugging Face · Yukang/LongAlpaca-12k](https://huggingface.co/datasets/Yukang/LongAlpaca-12k)。
