## 输入与适配

使用上游的 `test.jsonl`。默认 `mode: predict_output` 把代码和给定输入写进题面，参考输出来自源记录。`predict_input` 则从输出反推输入。场景只发送题面。

导出运行文件时保留 `code`、`input`、`output` 都有非空文本的记录。

## 上游数据卡

[Hugging Face · cruxeval-org/cruxeval](https://huggingface.co/datasets/cruxeval-org/cruxeval)。

发布版包含 800 个 Python 函数及其输入输出对。上游有两项评测，分别预测输入和输出。
