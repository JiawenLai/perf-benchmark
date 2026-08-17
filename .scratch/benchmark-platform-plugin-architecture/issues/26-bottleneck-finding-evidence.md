# 26 — 建立 Bottleneck Finding 证据模型

**What to build:** 让瓶颈、异常和聚类分析输出结构化、可追溯的 Finding，而不是只有自然语言描述。

**Blocked by:** 25 — 实现第一条 Baseline Analyzer 垂直链路

**Status:** ready-for-agent

- [x] Finding 包含类型、结论、confidence、时间窗和适用 Run/Trial。
- [x] Finding 能引用 metric、Fact、telemetry 或 profiler trace。
- [x] 聚类/异常算法、参数和版本进入分析 provenance。
- [x] 无充分证据时输出 unavailable/low-confidence，而不是虚构结论。
- [x] Finding 可被 Exporter 和 Presenter 消费。

## Implementation

`perf_benchmark.results.findings` provides the read-only `BottleneckAnalyzer`,
`BottleneckAnalysis`, `Finding`, and `EvidenceRef` contracts. It consumes the
versioned baseline analyzer output, classifies regressed metrics, preserves
metric/fact references, and emits explicit unavailable findings when context or
evidence is insufficient. `Finding.to_dict()` is the stable hand-off for
exporter and presenter plugins.
