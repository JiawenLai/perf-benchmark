## 输入与适配

导出包含 `trial_id`、`steps` 和 `input_tokens` 的 JSONL。空步骤会跳过，命令和观察按文本并入消息；每条有效轨迹发出一个快照。若 `input_tokens` 缺失，适配器用字符估算做 `max_isl` 过滤。

## 上游数据卡

[Hugging Face · yoonholee/terminalbench-trajectories](https://huggingface.co/datasets/yoonholee/terminalbench-trajectories)。
