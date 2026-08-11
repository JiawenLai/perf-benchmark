# 09 — Prefill and Decode Weighted Means

**What to build:** 让用户同时从算术、调和、token 加权和截断视角观察逐请求 Prefill/Decode throughput。

**Blocked by:** 04 — Steady and Steady-Core Windows

**Status:** resolved

- [x] Prefill 和 Decode throughput 在适用时报告 `am`、`hm`、`twm` 和 `tm`。
- [x] HM 只使用大于零的有效逐请求吞吐样本，无合格样本时显示 unavailable。
- [x] Decode TWM 使用逐请求 decode throughput 和 `completion_tokens - 1` 权重计算。
- [x] Prefill TWM 只使用指标契约定义的有效 token 权重，并将权重不可用显式反映在 availability 中。
- [x] Decode TWM、Decode HM 和 Trial output token throughput 保持三个独立可见指标。
- [x] 所有加权统计在五窗口中使用同一请求筛选和 unavailable 规则。

## Answer

Formula v6 现为 Prefill/Decode throughput 在每个可用窗口报告 AM、正值样本 HM、
Token-WM 和双侧 10% Trimmed AM。Decode Token-WM 以 `completion_tokens - 1`
加权逐请求 decode throughput；Prefill Token-WM 只纳入正 prompt token 权重。
两类 Token-WM 均直接在 SQLite 聚合，避免为每个窗口加载额外的 Python 权重列表。

HM 无正值样本时以 `no_positive_samples` 持久化为 unavailable；已有吞吐样本但
缺少合格 token 权重时，TWM 使用独立的 `no_valid_token_weights` reason。五窗口回归
锁定同一完整落窗请求筛选的精确 AM/HM/TWM/TM，并证明 Decode TWM、Decode HM 和
Trial output token throughput 是三个不同且在统一 HTML 矩阵中独立可见的指标。

验证：加权统计与 TPOT 聚焦回归 `5 passed`，投影/存储相关回归 `53 passed`，
非 Docker 全量测试 `1039 passed`；`uv lock --check`、全仓 Ruff、`compileall` 和
`git diff --check` 均通过。Docker/Ollama E2E 因本机 Docker daemon 不可用未执行。
