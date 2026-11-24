## 输入与适配

使用 OpenThoughts-114k 的 `default/train`。保留原记录的 `system` 和 `conversations` 并导出 JSONL。适配器发送 system 和各条 user 消息，用最后的 assistant 回复统计参考输出。按完整 split 测试时调整 `max_rows`。

## 上游数据卡

[Hugging Face · open-thoughts/OpenThoughts-114k](https://huggingface.co/datasets/open-thoughts/OpenThoughts-114k)。
