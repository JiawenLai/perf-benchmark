## 输入与适配

将 `OpenCodeInstruct` 的 `train/train` 导出为 JSONL。适配器读取 `input` 作为 user，以 `output` 作为参考输出，并按 `domain` 筛选。想读取整个 split 时，将 `max_rows` 设为 split 行数。

## 上游数据卡

[Hugging Face · nvidia/OpenCodeInstruct](https://huggingface.co/datasets/nvidia/OpenCodeInstruct)。
