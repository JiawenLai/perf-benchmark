## 输入与适配

下载官方仓库里的 `BFCL_v3_simple.json` 或 `BFCL_v3_live_simple.json`。源文件按行存储 JSON，复制为 `.jsonl` 后使用，并将 `subset` 设为对应的 `simple` 或 `live_simple`。

`question` 成为请求消息，`function` 转为 OpenAI `tools`。目标服务需支持 Chat 工具定义。

## 上游数据卡

[Hugging Face · gorilla-llm/Berkeley-Function-Calling-Leaderboard](https://huggingface.co/datasets/gorilla-llm/Berkeley-Function-Calling-Leaderboard)。
