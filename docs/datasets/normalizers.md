# Record Normalizers

Record Normalizer 解释 Arrow Record Batch 的字段语义并输出统一
`NormalizedRequest`。它与 JSON、Parquet、Hub streaming 等物理格式正交，也不等于
HTTP Protocol。

Canonical normalizers：

- 通用请求：`openai-messages`、`openai-completions`、`openai-embeddings`、
  `openai-rerank`、`openai-audio`；
- 公开单轮数据集：`alpaca`、`gsm8k`、`humaneval`、`longalpaca`、`longbench_v1`、
  `mbpp`、`math500`、`openqa`、`sharegpt-single`；
- 会话数据集：`sharegpt-multi`、`mt-bench`、`loogle`、`openai-conversation`；
- 生产记录：`production-trace`。

每个 Normalizer 通过 Registry capability 声明 ModelInput 类型、unit 类型、tokenizer、
shared prefix、session context 和媒体类型。Protocol 必须覆盖它可能产出的全部 capability。

详细配置见 [Dataset 配置](../configuration/dataset.md)，扩展方式见
[扩展 Dataset Loading Chain](extending.md)。
