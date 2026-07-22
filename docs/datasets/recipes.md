# 数据集 Recipe

`mapped-chat` 和 `conversation-recipe` 可以使用 `recipe`：`alpaca`、`code-review`、`gsm8k`、`humaneval`、`jsonkv`、`longbench_v1`、`mbpp`、`math500`、`mediway`、`openqa`、`sale-agent`、`sharegpt-single`、`sznsh`、`mt-bench`、`loogle`、`openai-conversation`。

会话 recipe（`sharegpt-multi`、`mt-bench`、`loogle`、`openai-conversation`）必须使用 conversation builder。

## 如何扩展单轮 recipe

单轮 recipe 位于 `perf_benchmark/datasets/recipes/`。每个数据集一个文件，只负责把源
字段映射为 `MappedRecord`；公共的 request ID、token 计算、metadata 和
`NormalizedRequest` 构造统一由 `normalizer.py` 完成。

新增 recipe 时：

1. 新增 `recipes/<name>.py`，实现 `map_record(row) -> MappedRecord`；
2. 在 `recipes/catalog.py` 增加一条名称到 `map_record` 的映射；
3. 在 `DatasetConfig.recipe` 的允许值和本页清单中加入名称；
4. 增加一条输入字段、输出 prompt/answer 和 token 统计行为测试。

不要把新数据集的字段判断继续堆到公共 normalizer，也不要为 recipe 复制 reader、
builder 或 sampling 逻辑。
