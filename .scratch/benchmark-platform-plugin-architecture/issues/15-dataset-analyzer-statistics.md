# 15 — 实现 Dataset Analyzer 统计产物

**What to build:** 对 Canonical Dataset 输出可审计的 session、system prompt、首轮长度、轮次增长和 token 分布统计。

**Blocked by:** 14 — 增加一个自定义 Dataset Decoder/Profile 示例

**Status:** resolved

- [x] 输出 Session Population、System Prompt 数量/长度和第一轮长度统计。
- [x] 输出每轮长度增长、输入/输出 token 分布和缺失值诊断。
- [x] 统计结果带算法、配置、输入指纹和 Plugin identity。
- [x] 大数据集统计使用有界内存。
- [x] 统计结果可被 Web/CLI/Generator 读取，不写入原始 Facts。

## Resolution evidence

Commits `3dd402d` and `f15b879` extend the bounded canonical dataset analyzer
with session population, system-prompt count/length, first-turn and turn-growth
statistics, token distributions, missing-value diagnostics, algorithm/config,
input fingerprint, and plugin identity. `tests/test_dataset_stats.py` covers the
bounded analyzer and its Web/CLI/Generator-readable report contract.
