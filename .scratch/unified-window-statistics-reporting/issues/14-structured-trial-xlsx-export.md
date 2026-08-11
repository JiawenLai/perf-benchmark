# 14 — Structured Trial XLSX Export

**What to build:** 让使用电子表格的用户在一个 workbook 中获得边界清晰的统计、请求明细和 Trial metadata。

**Blocked by:** 10 — Canonical Metric Criteria Contract

**Status:** resolved

- [x] workbook 包含独立的 metric statistics、request details 和 metadata sheets。
- [x] metric statistics sheet 使用与 CSV 相同的 Trial/window/metric/statistic 长表契约。
- [x] metadata sheet 保留 Run/Trial identity、workload kind 和冻结 workload configuration。
- [x] unavailable metric points 保留空 value、availability 和 reason，不在 XLSX 中丢行或写入伪造数值。
- [x] request details 超过单 sheet 行数限制时稳定分页，每个分页保留列头和顺序。
- [x] XLSX 生成使用现有成熟 workbook 依赖，不手写 spreadsheet 文件格式。

## Answer

Trial XLSX 使用现有 openpyxl write-only workbook，依次生成 `metric_statistics`、`metadata`
和一个或多个 `request_details` sheets。统计 sheet 与 CSV 共用同一长表查询；metadata 保存
Run/Trial identity、workload kind 和冻结配置。

NULL metric point 保留空 value、availability 和 reason。Request 明细按稳定顺序流式追加，
超过行限制时创建 `request_details_2` 等分页并重复列头。聚焦导出测试覆盖 unavailable、
分页、sheet 契约和有界 batch 行为。
