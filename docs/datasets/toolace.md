## 输入与适配

使用 ToolACE 的官方源记录，保留 `system` 与 `conversations` 并导出 JSONL。适配器从 system 文本提取工具定义并保留历史消息，最后的答案用作参考输出。目标模型端需支持 Chat `tools`。

场景使用能够解析出非空 JSON 函数数组、工具参数 schema 合法且会话消息非空的记录。

## 上游数据卡

[Hugging Face · Team-ACE/ToolACE](https://huggingface.co/datasets/Team-ACE/ToolACE)。
