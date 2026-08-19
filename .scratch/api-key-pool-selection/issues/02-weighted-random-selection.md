# 02 — 增加可复现的加权 random API Key Selection Policy

**What to build:** 在 API Key Set 和 round-robin 基线上增加 `random` 选择策略；协议 YAML 可配置与 Key 顺序对应的正有限权重，使用 Run Seed 和稳定逻辑请求身份按累计权重区间采样，并保持重试的原槽位 affinity。

**Blocked by:** 01 — 建立 API Key Set 与 round-robin 请求认证.

**Status:** complete

- [x] `api_key_strategy: random` 可用，未配置权重时每个 Key 默认权重 `1.0`。
- [x] `api_key_weights` 仅允许正的有限整数或浮点数，数量必须匹配 Key 数量；round-robin 配置权重时报错；未配置任何 Key 时策略/权重组合报错。
- [x] 采样使用稳定累计权重区间和 Run Seed/逻辑请求身份，结果不受并发调度顺序影响。
- [x] 同一逻辑请求的所有重试继续使用首次选择的 API Key Slot。
- [x] 增加权重验证、分布、Seed 可复现、并发无关和 retry affinity 的外部行为测试，并更新配置文档。
