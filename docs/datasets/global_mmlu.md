## 输入与适配

示例选择 `zh/test`。将相应语言 config 的 split 导出为 JSONL，保留 `question`、`option_a` 至 `option_d`、`answer` 和 `sample_id`。

更换语种时同时修改 YAML 的 `normalization.settings.language`，并使用该语种的完整 split。

## 上游数据卡

[Hugging Face · CohereLabs/Global-MMLU](https://huggingface.co/datasets/CohereLabs/Global-MMLU)。
