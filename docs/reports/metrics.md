# 指标与报告

报告从事实表和 `metric_points` 查询构建。所有表格必须保留完整指标；显示层可以分组或折叠，但不能删除内容。

## 延迟

- TTFT：首 token 时间；
- TPOT：每输出 token 时间；
- E2E：完整请求耗时；
- ITL：token 间延迟列表。

## 吞吐

- prefill throughput；
- decode throughput；
- input throughput；
- new input throughput；
- cached input throughput；
- output throughput；
- total workload throughput。

## 聚合

支持 mean、P50、P90、P95、P99、截尾均值和调和平均。调和平均列使用明确名称：`Harmonic mean (1 / mean TPOT)`。

投机解码原始字段存在时展示 accepted/rejected/draft 等指标；原始字段不存在时显示 `-`。
