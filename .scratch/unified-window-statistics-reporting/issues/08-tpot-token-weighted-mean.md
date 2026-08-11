# 08 — TPOT Token-Weighted Mean

**What to build:** 让 TPOT 用户获得按实际 decode token 数加权的独立 Token-WM，以便长解码请求按它们的真实 token 贡献影响结果。

**Blocked by:** 04 — Steady and Steady-Core Windows

**Status:** resolved

- [x] 每个请求的 TPOT Token-WM 权重固定为 `completion_tokens - 1`。
- [x] 只纳入 TPOT 有效、decode token 权重为正、且完整落在当前窗口内的请求。
- [x] Token-WM 等于按 decode token 数对逐请求 TPOT 加权后除以有效 decode token 总数。
- [x] 权重总数为零或无有效 TPOT 时，`twm` 保存为 NULL/unavailable，不返回零。
- [x] TPOT TWM 在所有可用窗口中独立显示，不被命名或计算为 Trial output token throughput。
- [x] 测试使用不同 TPOT 和 output length 的请求锁定精确加权口径。

## Answer

Formula v6 现在为每个可用窗口独立聚合 TPOT Token-WM。SQLite 聚合只选择
成功、TPOT 有效、`completion_tokens - 1 > 0` 且 `started_ns` / `completed_ns`
完整落在窗口边界内的请求；分子是有效 decode 时长总和，分母是有效
decode token 总数，等价于 `sum(tpot_i * (completion_tokens_i - 1)) /
sum(completion_tokens_i - 1)`。正权重的零 TPOT 仍是有效样本，只排除负 decode
时长。聚合在 SQLite 中完成，不随请求或 token 数增长 Python 内存。

无正权重或无有效 TPOT 时，每个可用窗口都保存 NULL + unavailable，不用零或
overall 回退。五窗口回归用不同 TPOT 与 decode token 权重锁定精确结果，同时覆盖
跨边界、测量结束后、失败、零权重、零 TPOT 和缺失 TPOT 请求。持久化和 Trial HTML 均将
`tpot/twm` 以 `ms/token` 的 Token-WM 独立显示，与 `workload_completion`
Trial output token throughput 的 `tokens/s` 事实分开。

Verification: TPOT 与 Prefill/Decode weighted focused tests `5 passed`；投影、Console
和报表聚焦回归 `47 passed`；非 E2E 全套 `1039 passed`；`uv lock --check`、
相关 Ruff、全包 `compileall` 与 `git diff --check` 通过。
