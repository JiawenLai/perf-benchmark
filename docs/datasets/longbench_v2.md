## 输入与适配

使用 `THUDM/LongBench-v2` 的 `train`。导出为 JSONL。每行的 `context`、问题和四项选择组成请求，`answer` 用作参考输出。`max_context_chars` 筛掉过长行，`truncate_chars` 截断保留的上下文。

下方统计使用完整原始上下文。创建测试时，可按目标模型支持的上下文长度调整这两个 YAML 字段。

## 上游数据卡

[Hugging Face · THUDM/LongBench-v2](https://huggingface.co/datasets/THUDM/LongBench-v2)。
