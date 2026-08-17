# 25 — 实现第一条 Baseline Analyzer 垂直链路

**What to build:** 对两个已完成 Trial 执行可比性校验和基线回归分析，输出带公式与环境证据的结论。

**Blocked by:** 23 — 让 Online Projection 与 replay Projection 收敛

**Status:** resolved

- [x] BaselineSet 能引用一个或多个历史 Trial。
- [x] 比较前校验 workload、protocol、Runtime、hardware、telemetry 和 formula identity。
- [x] 不可比输入明确失败或标注，不强行生成回归结论。
- [x] 结论包含指标、差异、阈值/质量规则和证据引用。
- [x] Analyzer 不修改原始 Facts 或 Projection。

**Evidence:** `perf_benchmark.results.baseline` exposes the validated `BaselineSet`
and read-only `BaselineAnalyzer` public seam. It compares completed persisted Trials
using workload identities plus persisted protocol/runtime fingerprints, hardware,
telemetry, and projection formula identity before reading metric points. Comparable
inputs produce explicit-rule, direction-aware threshold verdicts with absolute/relative
differences and references to metric points that actually exist. Mismatched or missing
environment evidence produces `incomparable` with no metric conclusions; zero or
partially absent baseline points remain `unavailable`. Direct
integration coverage in `tests/test_baseline_analyzer.py` verifies multiple historical
Trials, all six comparability dimensions including missing evidence, regression
formulas and evidence, lower-is-better failure/duration rules, zero and partial
baselines, incomplete Trials, and byte-for-byte-equivalent SQL dumps before and after
analysis. `tests/test_bottleneck_findings.py` verifies the downstream analyzer contract.
