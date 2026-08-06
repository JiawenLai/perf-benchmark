# datasets 模块边界

`datasets` 只负责把外部数据变成可由 engine 消费的 `WorkloadUnit`，不负责发请求、
保存 benchmark 结果或渲染报告，也不转换、脱敏、重采样或写回源数据集。

```text
source
  -> io         读取 JSONL/CSV/XLSX/Parquet/Arrow/HuggingFace/合成源
  -> adapters   把源记录标准化为 NormalizedRequest
     recipes    为特定数据集提供字段映射或多轮解析规则
  -> pipeline   外存准备、builder、sampling、cursor、dataset work store
  -> engine
```

目录职责：

- `adapters/`：把记录语义转换为统一 `ModelInput`；adapter 不负责物理文件读取，也不等于
  HTTP protocol。
- `recipes/`：公开数据集 adapter 内部复用的字段 mapper 或会话转换；不是 canonical
  配置层。复杂公开数据集可以直接实现专用 adapter。
- `io/`：只关心物理读取方式，不关心 adapter 或请求协议。
- `pipeline/`：数据准备、外存工作库、构建、采样和有界游标。
- `tokenization/`：本地 tokenizer 解析、指纹校验和 token counter。

扩展规则：

1. 新物理格式放 `io/`，实现有界 reader，并用 `@reader_plugin(...)` 注册；不要修改
   dataset prepare 主流程。
2. 新的公开数据集结构实现独立 `Record Normalizer` Plugin。简单字段映射可放
   `recipes/<name>.py` 复用 mapper，但对外仍直接暴露 adapter 名。
3. 内部、私有旧格式统一离线转换为 `openai-messages`，不再新增 runtime adapter。
4. Builder 由 workload 自动选择：请求 workload 使用 `independent-request`，会话 workload
   使用 `conversation-trace`，用户不配置 recipe/builder。
5. 新 reader/adapter/selector 不应修改 engine 或 protocol；新增后补 Registry、capability、
   manifest 和有界内存契约测试。
