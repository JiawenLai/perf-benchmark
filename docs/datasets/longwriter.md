## 输入与适配

使用 LongWriter-6k 的 `train` JSONL，保留 `messages`。适配器将写作指令映射成请求，用最后的 assistant 长文统计参考输出。YAML 至少设置 `max_rows` 或 `max_osl`，实跑长输出时还要设置 Executor 的输出上限。

## 上游数据卡

[Hugging Face · zai-org/LongWriter-6k](https://huggingface.co/datasets/zai-org/LongWriter-6k)。
