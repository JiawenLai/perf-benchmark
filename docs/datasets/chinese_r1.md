## 输入与适配

下载上游的 `distill_r1_110k.jsonl`。源 `input` 成为单轮 user，`reasoning_content` 和 `content` 合成参考输出。

使用前按目标会话数填写 `max_rows`，完整归一化需设为 110,000。
导出运行文件时保留 `input` 和 `content` 均非空的记录。

## 上游数据卡

[Hugging Face · Congliu/Chinese-DeepSeek-R1-Distill-data-110k](https://huggingface.co/datasets/Congliu/Chinese-DeepSeek-R1-Distill-data-110k)。
