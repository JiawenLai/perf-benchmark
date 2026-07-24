# 公开数据集 mapper

`perf_benchmark/datasets/recipes/` 保留了部分公开数据集的字段 mapper 和会话
转换实现。这是 adapter 内部的代码复用目录，不是用户配置中的第三层抽象。

Canonical TOML 直接使用数据集 adapter 名：

```toml
[dataset]
path = "data/gsm8k.jsonl"
format = "auto"
adapter = "gsm8k"
work_dir = "work/gsm8k"
```

不再使用：

```toml
adapter = "mapped-chat"
recipe = "gsm8k"
builder = "independent"
```

新增公开数据集时，可在 `recipes/` 增加 mapper，但必须对外注册为独立
`RecordAdapter` Plugin。复杂数据集直接实现专用 adapter，不要把 mapper 扩展成一门
通用 DSL。

具体注册和契约见 [扩展数据集 Reader 和 Adapter](extending.md)。
