## 输入与适配

示例选择 Aya Dataset 的 `default/test` 和中文 `zho`。保留 `inputs`、`targets` 和语种字段，导出 JSONL。适配器发送 `inputs`，用 `targets` 估算参考输出。

YAML 的 `max_rows` 决定归一化读取上限。完整处理一个 split 时，把它设为该 split 的行数。

## 上游数据卡

[Hugging Face · CohereForAI/aya_dataset](https://huggingface.co/datasets/CohereForAI/aya_dataset)。
