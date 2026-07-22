# datasets 模块边界

`datasets` 只负责把外部数据变成可由 engine 消费的 `WorkloadUnit`，不负责发请求、
保存 benchmark 结果或渲染报告。

```text
source
  -> io         读取 JSONL/CSV/XLSX/Parquet/Arrow/HuggingFace/合成源
  -> adapters   把源记录标准化为 NormalizedRequest
     recipes    为特定数据集提供字段映射或多轮解析规则
  -> pipeline   外存准备、builder、sampling、cursor、dataset work store
  -> engine
```

目录职责：

- `adapters/`：协议/源 schema 适配；新增一种通用输入 schema 时新增一个 adapter 文件。
- `recipes/`：具体数据集字段映射；单轮 recipe 一般只新增一个文件，再在 `catalog.py`
  注册。公共 token 计算和 `NormalizedRequest` 构造在 `normalizer.py`，不要复制。
- `io/`：只关心物理读取方式，不关心请求协议和 recipe。
- `pipeline/`：数据准备、外存工作库、构建、采样和有界游标。
- `tokenization/`：本地 tokenizer 解析、指纹校验和 token counter。

扩展规则：

1. 新文件格式放 `io/`，并在 `pipeline/composition.py` 注册 reader。
2. 新通用 schema 放 `adapters/`，并在 `pipeline/composition.py` 注册 normalizer。
3. 新单轮数据集优先放 `recipes/<name>.py`，实现 `map_record(row) -> MappedRecord`，
   然后在 `recipes/catalog.py` 注册；不要修改公共 normalizer。
4. 新多轮格式在 `recipes/` 中独立实现 parser，输出 turn pairs，复用 conversation
   reader/normalizer 的上下文处理。
