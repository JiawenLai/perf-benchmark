# 15 — Complete Run Comparison Reports

**What to build:** 让用户不需要事先挑选少数指标，就能在 HTML、CSV 和 XLSX 中对齐比较多个 Run 的完整 Point Summary 和 Trial Statistics。

**Blocked by:** 11 — Unified Console Matrices; 12 — Interactive Trial HTML Matrix; 13 — Trial Statistics and Request CSV Exports; 14 — Structured Trial XLSX Export

**Status:** resolved

- [x] Run Comparison 默认读取所有可比较 metric points，不要求用户通过 CLI 选择 metric 或 statistic。
- [x] 第一个 Run 固定为 baseline，后续 Run 只与相同 workload/scope/window/metric/statistic 的 baseline 值对齐。
- [x] baseline 缺失或为零时 percent change 为 unavailable，不生成无穷大或误导百分比。
- [x] HTML 将 `sweep-point` scope 显示为 Point Summary / robust evidence，将 `trial` scope 显示为 Trial Statistics，并支持筛选。
- [x] Comparison CSV/XLSX 使用统计长表，保存 Run status、model、Trial identity、baseline identity 和 percent change。
- [x] Comparison 查询保持 Trial 数和事实字节的有界封套，超出上限时给出明确错误。

## Answer

Run Comparison 现在直接读取全部当前 formula-v6 Trial points 和 repetition-v2 Point Summary，
不依赖用户挑选 metric/statistic。第一个 Run 是唯一 baseline；Trial 通过 workload、scope、
window、metric、statistic、unit 和 repetition index 对齐，Sweep Point 则忽略各 Run 不同的
point identity 后对齐，并在输出中保留双方 identity。

CSV 与 XLSX 使用同一统计长表，包含 Run status、model、Trial/scope identity、baseline identity、
percent change availability 和 reason。零 baseline、缺失 baseline 或 unavailable value 均输出
明确缺失态。HTML 分开显示 Point Summary 与 Trial Statistics，并支持全表筛选和局部横向滚动。
聚焦导出回归 `24 passed`；Ruff 与 `git diff --check` 通过。
