## 输入与适配

下载 LongBench v1 的子任务文件（JSONL），把需要发送的 `context` 和 `input` 拼成字符串 `question`。适配器发送这个字段，使用 YAML 中的 `output_tokens` 作为生成预算。

选择单轮长上下文内置场景，在启动页填写转换后的 JSONL 路径。

## 上游数据卡

[Hugging Face · THUDM/LongBench](https://huggingface.co/datasets/THUDM/LongBench)。
