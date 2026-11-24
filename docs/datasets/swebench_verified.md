## 输入与适配

选择 `SWE-bench/SWE-bench_Verified` 的 `test`，把含 `problem_statement` 的记录导出为 JSONL。题面会按 `max_chars` 截断为单轮 user 请求。补丁和测试脚本留在源记录里。

要回放多轮 SWE 对话，使用[OpenAI messages 适配器](openai-messages.md)里的内置多轮场景，并提供对话轨迹。

## 上游数据卡

[Hugging Face · SWE-bench/SWE-bench_Verified](https://huggingface.co/datasets/SWE-bench/SWE-bench_Verified)。
