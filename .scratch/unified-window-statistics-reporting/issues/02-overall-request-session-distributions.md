# 02 — Overall Request and Session Distributions

**What to build:** 让用户在 `overall` 矩阵中看到完整的请求、token、Prefill/Decode 和 Session 分布，所有指标使用同一 NumPy 统计口径。

**Blocked by:** 01 — Overall TTFT Statistics Tracer

**Status:** resolved

- [x] E2E、TPOT、ITL、input tokens、output tokens、Prefill throughput、Decode throughput 和适用的 Session 分布进入 `overall` 矩阵。
- [x] 每个分布都使用规范统计名，并保存单位、availability 和 valid/expected/missing sample counts。
- [x] 空样本、单样本和多样本的统计行为明确，不以零代替未定义值。
- [x] 双侧 10% Trimmed AM 从两端各删除 `floor(n * 0.1)` 个样本，样本不足 10 个时不删除。
- [x] 一次加载全部样本与按单遍 iterable 消费得到完全相同的统计结果。
- [x] 统一报表可显示所有新分布，不需要为每个指标实现独立显示路径。

## Answer

Formula v6 的 `overall` 矩阵现在以同一 NumPy 分布口径覆盖 E2E、TPOT、ITL、
input/output tokens、Prefill/Decode throughput、Session duration/turns 以及 Session
首轮和后续轮 TTFT。所有可用分布点现与 unavailable 点一样保存
valid/expected/missing sample counts；ITL 以持久化 interval 数作 eligible，Session
首轮/后续轮分别使用自己的候选请求数，不再共用全部 Session 请求分母。

高层 Session 投影测试通过 Persisted Run Facts 校验全部上述 `overall` 分布的
规范单位、availability 和计数，同时验证单样本 std 以 NULL +
`insufficient_samples` 持久化，并由同一 Trial HTML 矩阵显示全部分布。
公式测试另覆盖空样本、不足 10 样本不裁剪、10 样本双侧裁剪与单遍
iterable 等价性。投影/存储/Console/公式聚焦回归 `53 passed`；相关 Ruff、
results `compileall` 和 `git diff --check` 通过。
