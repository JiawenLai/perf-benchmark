## 输入与适配

使用 AgentTrove 的 `default/train`，将 `conversations` 导出为 JSONL，保留消息角色和正文。场景每行发出一个对话快照。末尾 assistant 留作参考输出，有合法 `tool_call_id` 的工具回复可留在历史里。

配置 `max_rows` 控制处理行数。源轨迹里的命令、二进制或评测脚本仅作上游数据，压测只发送整理后的请求。

## 上游数据卡

[Hugging Face · open-thoughts/AgentTrove](https://huggingface.co/datasets/open-thoughts/AgentTrove)。
