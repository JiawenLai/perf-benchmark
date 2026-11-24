## 输入与适配

按 YAML 的 `normalization.settings.config` 选择 OpenR1-Math-220k 的配置和 `train`，导出 JSONL。适配器发送题面 `problem`，保留源提供的参考生成作为输出统计依据。整个 split 压测时把 `max_rows` 调到完整行数。

## 上游数据卡

[Hugging Face · open-r1/OpenR1-Math-220k](https://huggingface.co/datasets/open-r1/OpenR1-Math-220k)。
