# Dataset adapters

Adapter 解释 `RawRecord` 的字段语义并输出统一 `NormalizedRequest`。它与物理
`format` 正交，也不等于 HTTP protocol。

Canonical adapter：

- 统一内部语义：`openai-messages`、`openai-completions`、`openai-embeddings`、
  `openai-rerank`、`openai-audio`；
- 公开单轮数据集：`alpaca`、`gsm8k`、`humaneval`、`longbench_v1`、`mbpp`、
  `math500`、`openqa`、`sharegpt-single`；
- 会话数据集：`sharegpt-multi`、`mt-bench`、`loogle`、`openai-conversation`。

`mapped-chat` 和 `conversation-recipe` 不再是 canonical adapter，只用于旧配置转换。
内部、私有旧格式应离线转换为 `openai-messages`。`time-replay` 已退役：历史
chat/completion 分别使用 `openai-messages`/`openai-completions`，回放行为由
workload、selector 和 orderer 表达。

每个 adapter 通过 Registry capability 声明：

- 产生的 `ModelInput` kind；
- 支持独立请求还是会话 unit；
- 是否支持 tokenizer、shared prefix 或特定 session context。

详细配置见 [Dataset 配置](../configuration/dataset.md)，扩展方式见
[扩展数据集 Reader 和 Adapter](extending.md)。
