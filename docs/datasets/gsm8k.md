## 输入与适配

下载 `openai/gsm8k` 的 `main` 配置，按需选择 `train` 或 `test`。将 Parquet 导出为 JSONL，保留 `question` 与 `answer`。

每道题成为一个单轮请求。适配器在题面后加上逐步解题提示，使用 `answer` 统计参考回答长度。

## 上游数据卡

[Hugging Face · openai/gsm8k](https://huggingface.co/datasets/openai/gsm8k)。

上游数据卡说明，题目通常需要 2 至 8 步计算。`main` 的答案保存解题过程和最终数值，另有带引导问题的 `socratic` 配置。此页统计 `main`。
