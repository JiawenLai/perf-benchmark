## 输入与适配

从 Google IFEval 的 `train` 读取全部提示，ModelScope 镜像的文件是 `ifeval_input_data.jsonl`。把 JSONL 放入工作台的数据目录。

每行的 `prompt` 成为一个 user 请求。`instruction_id_list` 和 `kwargs` 用于上游评测规则，压测时只发送提示正文。

## 上游数据卡

[Hugging Face · google/IFEval](https://huggingface.co/datasets/google/IFEval)。

Google 在发布说明里将这份数据描述为 IFEval 使用的提示集合。评测代码和源数据位于 [Google Research 的 IFEval 目录](https://github.com/google-research/google-research/tree/master/instruction_following_eval)。
