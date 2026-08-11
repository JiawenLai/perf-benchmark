# 12 — Interactive Trial HTML Matrix

**What to build:** 让 Trial HTML 用户在不丢失任何 metric point 的前提下，通过分组、折叠和搜索快速找到关心的指标。

**Blocked by:** 10 — Canonical Metric Criteria Contract

**Status:** resolved

- [x] HTML 以 `Metric × Statistic × Window` 矩阵展示所有 Trial-scope metric points。
- [x] 指标按 latency/throughput、load、request/session、cache/concurrency 等用户可理解的类别分组并可折叠。
- [x] 文本筛选可按指标、窗口或统计名过滤行，清空后恢复完整矩阵。
- [x] unavailable 值、reason、单位和样本数有明确且一致的显示。
- [x] 宽表只在自身容器内滚动，桌面和移动视口都不产生 body 横向溢出或区块重叠。
- [x] HTML 只消费报表查询返回的 metric points，不重新实现统计公式。

## Answer

Trial HTML 现在由查询层加载的 formula-v6 metric points 生成三组矩阵。Latency 与
operational 组可折叠，三组均支持按 metric、statistic 或 window 筛选；宽表被限制在
独立滚动容器中。Token 总量、每请求均值和其余 canonical catalog points 均进入矩阵，
Session/cache 行仍按适用性隐藏。

查询层同时保留每个统计点的 availability 和 unavailable reason，HTML 对 NULL 值显示
`Unavailable (reason)`，并保留单位与 `n/eligible_n`。聚焦回归 `62 passed`，最终桌面、
移动与交互视觉验收由 ticket 16 统一执行。
