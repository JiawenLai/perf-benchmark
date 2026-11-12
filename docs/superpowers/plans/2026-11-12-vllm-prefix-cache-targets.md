# vLLM 多端点 Prefix Cache 观测实施计划

## 目标

让普通 Run 可选配置 vLLM 指标端点，在每个 Trial 的正式流量前后各抓一次，保留端点与 DP rank 的查询 token、命中 token、命中率和采集覆盖。适用于单入口多 rank，也适用于多个 Pod 或 PD 分离的 prefill 端点。

## 设计

- `application.prefix_cache` 接受具名 `/metrics` URL 列表和单次抓取超时。显式配置在准备阶段完成后采样，普通 Run 也能使用。沿用独占 vLLM 准备自带的单地址观测路径。
- 每个端点的 hits 和 queries 来自同一份 Prometheus 文本。以完整标签集核对前后序列，按端点、`model_name`、`engine` 输出差分。本地缓存和 KV Connector 分别计算。端点或指标族缺失、计数回退和零查询均有明确状态。
- Trial 的现有 `prefix_cache_*` overall 指标使用所有有效目标的本地 token 增量之和计算。只在本地指标覆盖全部配置目标时发布 overall 值。部分采集成功时，诊断仍保留成功端点与覆盖情况。
- 复用 `TrialMetricReport.diagnostics`、SQLite/Parquet `measurements` 和 Run evidence API。evidence 批量读取 Trial 诊断，工作台测试信息中提供可读明细。服务计数器描述被抓取服务在采样窗口内的活动，共享服务的其他流量可能计入。
- 本轮验收围绕多端点观测。冷启动和已预热的专项对照沿用已有实验工具。

## 实施与验收

- [x] 为两份快照的差分补回归测试，再实现本地缓存和 KV Connector 的分组统计，覆盖零查询、指标缺失、序列变化和 counter reset。
- [x] 接入普通 Run。用多个本地 `/metrics` 端点验证请求次数、窗口基线、加权命中率、部分采集以及 Trial 状态。检查 SQLite 和 Parquet 读取。
- [x] 在工作台显示覆盖、端点、模型、rank、查询和命中 token。补配置示例和口径说明，覆盖不可用和零查询的展示。
- [x] 运行 `uv lock --check`、`uv run pytest`、前端测试和构建，检查与本次改动相关的 diff。

## 验证结果

- 基于 `0a89d747` 的隔离分支通过锁文件检查。Python 定向 134 项通过，全量 3661 项通过、63 项跳过、2 项未选中。前端 466 项通过，生产构建通过。

### 双端点 mock 验收

真实 CLI 读取 YAML，向本机 mock 推理入口发送请求，并访问两个独立端口的 vLLM 格式 `/metrics`。推理入口将请求分配到两个端点的三个模拟 rank。每组均完成 4 个正式请求，Run 和 Trial 均成功，两个端点各收到两次抓取。SQLite、永久 Parquet 和 evidence API 的诊断明细一致，SQLite 与 Parquet 的 overall 指标一致。

| 场景 | 本地覆盖 | Connector 覆盖 | 本地 overall 与异常原因 |
| --- | --- | --- | --- |
| 双端可用，先发 2 个预热请求 | 2/2 | 1/2 | 预热后采基线，正式查询 20 token、命中 8 token、命中率 40% |
| 第二个端点收尾返回 HTTP 503 | 1/2 | 1/2 | overall 不可用，故障端记录 `prefix_cache_metrics_http_failed` |
| 第二个端点本地计数器重置 | 1/2 | 2/2 | overall 不可用，故障端本地记录 `prefix_cache_counter_reset`，其 Connector 仍为 2/4 |
| 第二个端点本地 rank 集合变化 | 1/2 | 2/2 | overall 不可用，故障端本地记录 `prefix_cache_series_mismatch`，其 Connector 仍为 2/4 |

任一故障场景均保留健康端的两个 rank 明细。第一个端点的 Connector rank 1 保留零查询和零命中，命中率为空。表内数字均由 mock 计数器产生。真实多节点部署仍待验收。

从仓库根目录复现。脚本通过断言后逐行输出每组 JSON 结果。

```bash
HF_HUB_OFFLINE=1 HF_DATASETS_OFFLINE=1 uv run python benchmarks/prefix_cache_multinode_mock.py
```
