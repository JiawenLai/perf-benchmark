## 输入与适配

从发布源下载 `train.json` 或 `valid.json`，把 JSON 数组转为 JSONL。`instruction` 和可选 `input` 组成 user，`output` 为参考回答。当前 `limit` 允许 200 至 500，按顺序截取源记录。

## 上游数据卡

[Hugging Face · likaixin/InstructCoder](https://huggingface.co/datasets/likaixin/InstructCoder)。
