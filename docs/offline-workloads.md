# 离线负载

`perf-benchmark dataset stats` 分析本地来源，`dataset generate` 从 random、seed 或 profile
模式生成请求，`dataset compare` 对比离线画像及服务结果。这三条命令的配置和样例在
[`examples/corpus/`](../examples/corpus/)；发布采用临时目录与原子 rename，产出 Parquet、画像和
manifest，不写入 Run 的 SQLite。

`dataset prepare-trace` 负责六个生产 Trace 的本地来源读取、来源专属请求正文合成、验证与原子
发布。它输出 Parquet、`manifest.yaml` 与可编辑的 `input.yaml`；用法、下载来源与限制见
[生产 Trace](production-traces.md)。这些准备工作完全在 Run 外完成，Runner 不使用原始 Trace
或随机正文生成器。

## 数据流与内存边界

`stats` 和 `generate` 复用 Loader、Normalization 与公共 tokenizer。归一化后的 Arrow
metadata 在 64 MiB 内直接保留批次；超过该值后写入命令私有的临时 Parquet，再由单线程
DuckDB 以 512 MiB 排序内存限制输出 Arrow 批次。请求正文始终由临时 BlobStore 持有，
不会写入 metadata 排序文件。`generate` 在产出请求后重新分析准备包，`compare` 只读取
离线画像或 Run 的 ResultReader；四条命令均在 Run 测量路径之外。

同机、同一份本地随机生成包的离线分析对照：40,000 Turn 的墙钟时间从 3.28 秒变为
3.44 秒、峰值 RSS 从 437 MB 降为 383 MB；400,000 Turn 从 21.30 秒变为 25.97 秒、
峰值 RSS 从 2.32 GB 降为 1.80 GB。大数据集通过临时落盘换取较低峰值内存；这些是
客户端离线处理结果，不代表 serving 性能。

已知官方数据集的字段、时间单位、hash 块和因果关系继续由确定性代码严格校验。
[TypeSafe 的构建指南](https://docs.typesafe.ai/concepts/how-to-build-with-system-one.md)也将
确定性规则和副作用留给代码。若以后接入未知数据集，语义判断适合放在独立的离线
“字段映射建议”步骤：从已发现的候选字段中选择可能的时间、输入长度和会话字段，
保留概率与人工审核结果；正式准备仍须用明确、固定的映射和校验。当前没有引入模型调用。
