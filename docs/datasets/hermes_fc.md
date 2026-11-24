## 输入与适配

用 `func_calling_singleturn/train`，将其导出为 JSONL，每行保留 `tools` 和 `conversations`。

适配器将 tools JSON 转成 OpenAI 工具定义。assistant 正文中的 `<tool_call>…</tool_call>` 以文本保留，历史调用统计按结构化 `tool_calls` 字段计算。

场景要求每行有非空工具定义，导出时过滤工具列表为空的行。

## 上游数据卡

[Hugging Face · NousResearch/hermes-function-calling-v1](https://huggingface.co/datasets/NousResearch/hermes-function-calling-v1)。
