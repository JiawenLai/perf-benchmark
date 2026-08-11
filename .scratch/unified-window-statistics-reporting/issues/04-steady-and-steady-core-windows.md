# 04 — Steady and Steady-Core Windows

**What to build:** 让 capacity 分析用户可查看 occupancy policy 识别的真实 steady 区间，以及去掉 steady 进出边界后的核心区间。

**Blocked by:** 03 — Tail Measurement Windows

**Status:** resolved

- [x] `steady` 边界只来自 Trial 冻结 occupancy policy 的有效投影结果。
- [x] `steady_core` 按 steady 墙钟时长去掉开头和结尾各 10%，不与按指标值排序的 Trimmed AM 混用。
- [x] `steady` 和 `steady_core` 保存精确边界、时长、availability 和 unavailable reason。
- [x] 未达 occupancy threshold、steady 太短或 core 边界无效时，相应窗口显式 unavailable。
- [x] 不保留用户可配置的 steady fallback，不将其他窗口的数值写入 steady 窗口。
- [x] 统一报表以固定顺序展示全部五个窗口。

## Answer

The existing projection path now derives `steady` exclusively from the frozen occupancy
policy and derives `steady_core` by trimming the steady wall-clock interval by 10% at
each edge. Both windows persist exact nanosecond bounds, duration, availability, and an
explicit unavailable reason in `trial_windows`; sparse or invalid windows never copy
overall values. The fixed `WINDOW_ORDER` is used by formula, persistence, console, and
HTML reporting. Occupancy and projection regression tests cover target-not-reached,
steady-too-short, invalid core bounds, and the available steady/steady-core cases.

Verification: the focused projection, formula, console, and export tests pass; Ruff,
`compileall`, and `git diff --check` pass.

The completion audit additionally preserves the occupancy failure identity in both Trial
metadata and `trial_windows`: `not_applicable`, `target_not_reached`, and
`steady_too_short` no longer collapse to a generic window reason, while an invalid core
derivation records `steady_core_invalid`. A persisted-facts projection test locks the
0–3s steady and 0.3–2.7s core bounds, proves the empty core distribution does not copy
steady samples, and verifies the five HTML headers in canonical order. Focused projection,
storage, Console, HTML/export, and artifact regression: `99 passed`.
