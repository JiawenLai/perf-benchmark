# 11 — Unified Console Matrices

**What to build:** 让命令行用户通过三张集中且可扫描的表格理解全部负载，不再看到指标被零散、重复打印。

**Blocked by:** 10 — Canonical Metric Criteria Contract

**Status:** resolved

- [x] Console 只使用 Load Overview、Latency & Throughput Statistics、Request, Session, Cache & Concurrency 三类主要统计表。
- [x] 每个指标行可横向比较固定顺序的五个窗口，并显示适用的统计值。
- [x] 行内显示单位、`n/eligible_n`、HM/TWM 和 unavailable 状态，长文本不破坏表格结构。
- [x] 同一 metric point 不在 headline、分布表和附加时间窗表中重复打印。
- [x] Session、cache 或 speculative decoding 等可选行只在该 workload 真实有数据时显示。
- [x] Console 验收测试断言用户可见文本和数值，不绑定 Rich 的私有 render tree。

## Answer

Console 现在只输出三张统一矩阵，固定按五个窗口横向比较负载、分布统计和
request/session/cache/concurrency 指标。分布行包含单位、`n/eligible_n`、HM、TWM
和 unavailable；完整 reason 作为表后注记输出，避免长文本破坏固定宽表。

Session 与 cache 行由实际 metric points 决定是否显示，旧 headline、分散分布表和
附加窗口吞吐表已删除。验收测试只检查最终 Console 文本。聚焦回归 `62 passed`，
Ruff 和 `git diff --check` 通过。
