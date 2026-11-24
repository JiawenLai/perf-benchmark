## 输入与适配

使用 ShareGPT 的清洗版数据，先把 JSON 数组导出为 JSONL。每行必须有唯一的 `id`，`conversations` 中依次为完整的 `human`、`gpt` 消息对，`value` 为非空文本。

上游 V4.3 文件中也有不成对、角色不同或正文为空的记录。先按上述字段规则筛选，再将转换后的文件填写到内置场景。

内置多轮场景用数据集的原始 assistant 回复组成历史。下一轮请求包含这些历史和当前提问，可用下方逐轮统计衡量上下文增长。

## 上游数据卡

[Hugging Face · Aeala/ShareGPT_Vicuna_unfiltered](https://huggingface.co/datasets/Aeala/ShareGPT_Vicuna_unfiltered)。

发布者说明该版本重新发布了 Vicuna 的 ShareGPT 数据，包含后续清洗。页面的画像来自固定版本的 `ShareGPT_V4.3_unfiltered_cleaned_split.json`。
