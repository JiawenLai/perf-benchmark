## 输入与适配

下载 `preference/validation` 的 JSONL 压缩文件，解压后挂载。请求使用 `context`，参考答案根据 `overall_preference` 的正负选择。默认 `on_tie: skip` 跳过平分记录。

导出时保留 `context` 消息正文和两个候选回答都非空的记录。

## 上游数据卡

[Hugging Face · nvidia/HelpSteer3](https://huggingface.co/datasets/nvidia/HelpSteer3)。
