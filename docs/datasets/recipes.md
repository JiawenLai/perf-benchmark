# 公开数据集 mapper

`perf_benchmark/datasets/recipes/` 保留了部分公开数据集的字段 mapper 和会话
转换实现。这是 normalizer 内部的代码复用目录，不是用户配置中的第三层抽象。

Canonical TOML 直接使用数据集 normalizer 名：

```toml
[dataset]
path = "data/gsm8k.jsonl"
work_dir = "work/gsm8k"

[dataset.normalizer]
kind = "gsm8k"
```

不再使用：

`mapped-chat + recipe` 与字符串 builder 已删除，不再解析或转换。

新增公开数据集时，可在 `recipes/` 增加 mapper，但必须对外注册为独立
`Record Normalizer` Plugin。复杂数据集直接实现专用 normalizer，不要把 mapper 扩展成一门
通用 DSL。

具体注册和契约见 [扩展 Dataset Loading Chain](extending.md)。
