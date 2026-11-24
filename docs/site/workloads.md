# 数据与工作负载

选择适配器，检查样本与长度，并准备可复现的负载。

## 检查与画像

从[兼容数据集](/docs?page=datasets)查找格式、下载地址和 `pipeline.normalization.plugin`。详情提供来源样本画像，以及可下载和导入的场景 YAML。多轮画像以同一会话相邻请求的完整输入长度做差。

```bash
uv run perf-benchmark dataset inspect examples/openqa-sample.yaml
```

inspect 检查 Loader schema 和字段，配置带完整准备阶段时还可检查选中 Session/Turn 与长度覆盖。

## 生成与对比

`dataset stats` 生成数据画像，`dataset generate` 生成离线数据，`dataset compare` 对比画像和结果。合成数据的 token 含义取决于表示与 tokenizer，离线画像需随数据版本保存。

## 协议与生产轨迹

Embedding 输入与 Rerank 的 query/documents 各有对应 workload 和 Executor。匿名生产轨迹先用 `dataset prepare-trace` 生成 Parquet，再按相应 scheduler 回放。AgentX 因果回放配置见[AgentX 详情](../datasets/agentx.md)。

## 负载复现

保存数据版本、tokenizer、seed、调度与缓存条件。同一份配置的多 Trial 可重放同一份 PreparedCorpus。主动缓存预热和正式发压在配置中分开表达。

详见[离线负载工具](../offline-workloads.md)和[生产轨迹准备与运行](../production-traces.md)。
