## 输入与适配

下载 `data/interactive_agent.jsonl`，准备字段类型一致的 JSONL 后挂载。上游工具 schema 的部分字段同时使用对象和 JSON 字符串，完整原文件可能在 Loader 解析时失败。

发送 `messages` 和转换后的 `tools`。最后一条 assistant 回复作为参考输出。

## 上游数据卡

[Hugging Face · nvidia/Nemotron-Agentic-v1](https://huggingface.co/datasets/nvidia/Nemotron-Agentic-v1)。
