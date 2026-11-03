# AISBench 一次停滞：等待点，不是普遍不兼容

日期：2026-10-29。基线 tip `da0e3f72b77d1f03179a37a02fe354baee0aa446`（#104 RS-1 之后的 master）。Wave-2 Eng 顺序第 2 张。

这张卡只回答一件事：SGLang 随机 C1 R1 的 AISBench 为什么没有终报，现场停在哪个等待点。已经能写下来的是这一次案例的事实和几个可指认的 harness 等待上限。客户端内部的调用点没有被本仓库捕获，所以原因仍是未证明。CLEAR 指这一次等待点说得诚实，或诚实地标成 not-reproduced / 离线。CLEAR 不是工具排名，也不是「AISBench 与 SGLang 普遍不兼容」。

锁与入口：

- 锁：`researchy/ac-lock-2026-10-29-rs3-aisbench-stall.md`
- Notion：https://app.notion.com/p/40891aaf20ca810db042d8de489cd02e
- 对照表：`benchmarks/real_serving_validation_2026_10_28/comparison_tables_and_open_issues.md`
- 汇总：`benchmarks/real_serving_validation_2026_10_28/RESULTS.md`
- 问题行：`researchy/real-serving-open-issues-map-2026-10-28.md`
- 当次采集：`RESULTS.md`、`sglang_seven_tool_results.md`、`vllm_seven_tool_results.md`
- 计划里的「无请求级 timeout」：`benchmarks/real_serving_validation_2026_10_28/PLAN.md`

公式、单位和分母不在这张卡里改。历史用量和缓存表不改。

## 已发表的这一次

2026-10-28 SGLang 七工具矩阵里，案例 `r01-random-c1-aisbench`：

| 事实 | 已发表值 | 出处 |
| --- | --- | --- |
| 原生成功 partial detail | 11 | `sglang_seven_tool_results.md` |
| 服务进度 | POST 12 / RECV 11 | 同上，也写作对照表里的 POST 12、RECV 11 |
| 取消时刻 | 659.75 秒；对照表写作约 660 秒 | 采集与对照表 |
| 停止方式 | 授权取消独立进程组 | 采集 |
| 最终原生报告 | 没有 | 采集、对照表、RESULTS |
| 请求级 timeout | 没有 | PLAN |
| `--debug` monitor 退出 | 预期行为，不是这次停滞的原因 | 采集 |

对照表的 R1 单元格是「取消、无终报」。R2 是另一行，16/16 通过。不能把 11 条补成 16，不能补失败数，不能补延迟，也不能把「约 660 秒」改写成某颗默认计时器的超时值。

采集还写了：客户端在服务 decode 完成后仍等待 TCP。这是现象。本仓库没有线程转储或套接字现场，所以这个等待点的调用位置保持 `unobserved`。不能把这句话升级成已经证明的根因。

## 可指认的等待点

这些是标签，不是原因裁定。`proves_cause` 全部为 false。

| 等待点 | 在哪里 | 对这次已发表案例 |
| --- | --- | --- |
| 适配器子进程超时 | `evalscope_aisbench.py` 的 `subprocess.run(..., timeout=)`，默认 240 秒 | 没有记录成已触发。659.75 不是 240 |
| 矩阵进程组等待 | `compare.py` 新建会话，`process.wait(timeout=args.timeout + 60)`，默认 1800+60 = 1860 秒，然后 `killpg` | 已记录的是授权取消进程组。659.75 小于默认 1860，所以默认计时器不是这次停止。本仓库没有当时的更短 `--timeout`，不能补写成 `TimeoutExpired` |
| decode 之后的 TCP 等待 | 采集中的现象 | 调用点未定位 |
| 最终摘要缺失 | `extract_aisbench` 要求恰好一份 `fixed-prompt.json` | 这是没有终报的结果，不是原因。部分明细不替补正式终报 |
| `--debug` monitor 退出 | 原生 debug 任务 | 已排除。预期行为 |
| 请求级 timeout | 无 | PLAN 写明当时没有 |

后续 7 组 AISBench（随机 C1 R2、随机 C4 两轮、GSM8K C1/C4 两轮）在同一张 SGLang 矩阵里完成。vLLM 矩阵的 8 组 AISBench 也没有复现这一次。它们只是对照：说明不能把这一次写成整个平台不可用，也说明不能把「后来跑完了」写成这一次的等待点已经找到，更不能写成普遍兼容或普遍不兼容。

## 复验怎么标

`benchmarks/aisbench_stall_wait_point.py` 不发请求，不改超时默认值。

- 不传服务地址，或 `:30000` 连不上：`offline`，Soft-OK。`stall_reproduced` 保持空。这不是一次活的 not-reproduced，因为没有跑。
- 端口开着：`live_reverify_not_executed`。不自动开一轮 AISBench，不编造耗时。
- 另一次运行必须使用新的 run id，不能复用 `r01-random-c1-aisbench` 或其余 7 个已发表 id。写出最终报告时，标签是 `not_reproduced`，`card_failed` 为 false。卡片不因为没有再停滞而失败。
- 新 run 没有终报、计数又不齐：`observation_incomplete`。不把 11/12/11 填进去。
- 新 run 自己测到了耗时，才可以带上 `elapsed_measured: true` 和精确十进制字符串。不测就不写。浮点秒会被拒绝，避免把 659.75 从二进制里再造一遍。
- 调用方如果直接给出原因，或给出普遍不兼容的结论，标签器拒绝这条复验。已发表案例仍是 `documented_single_case`，原因仍是 `unproven`。

RS-1 已完成不等于这张卡已完成。RS-2 和 #97 不是这次停滞。#104 与 #99–#103 不在这张卡里重做。

## 复算

```bash
uv run python benchmarks/aisbench_stall_wait_point.py
uv run pytest tests/performance/test_aisbench_stall_wait_point.py tests/core/test_code_size.py -q
```

报告里的 `clear` 是 `wait_point`，`general_incompatibility` 是 false，`cause` 是 `unproven`，`formula_changed` 是 false，`history_rewritten` 是 false。软核心应保持 tip 上的约 10963，不超过 11000。Researchy 与 QA Mac 的双绿用这份契约重跑；本变更不代替那两次审查。

## W3-5 不在这页

2026-11-03 的 Formal 重测是另一张卡，写在 `docs/research/aisbench-stall-waitpoint-live-2026-11-03.md`。这页仍是 RS-3 Soft-OK。它不是那张 Formal 的证明，也不改上面的已发表事实。
