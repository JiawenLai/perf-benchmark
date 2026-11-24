## 输入与适配

选择 Toucan 的 `SFT/train`，将源行导出为 JSONL。适配器读取 `messages` 与 `tools`，将每条轨迹构造成一个请求快照，保留工具定义和历史工具调用。

`max_rows` 与 `max_isl` 可控制读取上限和输入规模，完整源统计要记录这两项限制。

## 上游数据卡

[Hugging Face · Agent-Ark/Toucan-1.5M](https://huggingface.co/datasets/Agent-Ark/Toucan-1.5M)。
