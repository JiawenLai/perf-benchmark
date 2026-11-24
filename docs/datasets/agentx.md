## 输入与适配

从发布者下载 Full 或 256K 轨迹。使用[准备 YAML](../../examples/agentx-prepare.yaml)，配置官方轨迹、UTF-8 文本语料及目标 tokenizer，再运行：

```bash
uv run perf-benchmark dataset prepare-trace agentx-prepare.yaml --output /path/to/agentx-prepared
```

上传场景时选择准备出的 `data.parquet`（格式 v3）。使用 Chat 快照和因果关系回放。公开数据匿名化了原始 system prompt、工具正文和 assistant 内容。

## 上游数据卡

[Hugging Face · semianalysisai/cc-traces-weka-062126-256k](https://huggingface.co/datasets/semianalysisai/cc-traces-weka-062126-256k) · [发布者资料](https://inferencex.semianalysis.com/datasets)。
