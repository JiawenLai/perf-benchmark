# Per-user 回放时长、缓存隔离与 SLO 并发搜索

2026-11-10 在 Windows Docker 的 RTX 4070 Ti SUPER 16 GB 上，用 Qwen3.5-4B 和冻结的 SWE-Bench OpenAI 负载验证 per-user 回放时长。另用 OpenAI Chat 请求验证 SGLang 和 vLLM 的缓存隔离。perf-benchmark 构建的 Git 树与 #139 合并提交 `9fa2439b` 相同。

## 10、15、20 分钟窗口

时长复测用 vLLM 0.32.0（镜像 `befccf0e7e40`）、65,536 token 上下文、C8、活跃 Session 上限 8。冻结清单有 324 个用户组、2,610 条请求，SHA-256 为 `7613559d92c720a5e7d7d29b70662cce2d3f53291924d6161dc015b801831569`。服务冷启动，起始请求、token 和缓存计数均为零。运行内开启 prefix cache，Executor 使用 `cache_isolation: none`。

| 累计窗口 | 截止前完成 | 输出吞吐 | TTFT P95 | TPOT P95 | E2E P95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 10 分钟 | 123 | 49.61 tok/s | 42.84 s | 70.16 ms/token | 65.18 s |
| 15 分钟 | 182 | 52.01 tok/s | 50.93 s | 79.02 ms/token | 65.33 s |
| 20 分钟 | 244 | 50.75 tok/s | 51.60 s | 93.02 ms/token | 74.93 s |

吞吐和 P95 取各截点前收到 `[DONE]` 的成功请求。输出吞吐使用服务端 usage。三个截点来自同一次 20 分钟运行，各有 8 条此前已发出、随后才完成的请求。10 和 15 分钟后仍持续发压，20 分钟时实际停发并排空。把各截点前已发出的请求纳入后续完成统计，10/15/20 分钟的 TPOT P95 分别为 69.83/78.11/94.62 ms/token。

相对本轮 20 分钟，10 分钟吞吐低 2.23%，TPOT P95 低 24.58%。15 分钟吞吐高 2.50%，TTFT、TPOT、E2E P95 分别低 1.30%、15.05%、12.81%。上轮独立 10 分钟的吞吐为 49.76 tok/s，TPOT P95 为 104.33 ms/token。两次 10 分钟观测的吞吐仅差 0.29%，TPOT P95 相差 32.75%。两次 20 分钟的输出吞吐相差 0.24%，窗口内有 214 条同正文成功配对。

本轮 Run `run-2cd1281f1744` 退出 0，排空后共 252 条成功。SQLite 和 Parquet 的 Turn、Attempt 状态一致。上轮独立 20 分钟的 Run `run-587d53f2069e` 有 260 条成功、7 条 502，退出码为 1。本轮未复现 502。正式 Trial overall 的 TTFT、TPOT、E2E P99 为 59.42 s、144.62 ms/token、106.87 s，每项有 252 个有效样本。表中的固定窗口 P95 与 SQLite overall 统计分别使用各自的请求集合。

## 不重启服务的缓存隔离

分别在 SGLang 0.5.23（镜像 `f832b5c39559`）和 vLLM 0.32.0 上保持服务进程运行。每种模式走生产链路执行两个 Trial，每个 Trial 请求两次相同正文。无隔离时，第二个 Trial 的首请求在 SGLang 和 vLLM 分别命中 1,152 和 1,056 tokens。短公共前缀下，`salt` 和 `first_turn_prefix` 的新 Trial 首请求均为 0，Trial 内第二条请求仍可复用缓存。

长共享 system 对照使用实际 Executor 构造的正文直接发 HTTP。它按两个新作用域分别检查首请求，服务端 usage 与命中计数增量一致。

| 引擎 | 无隔离重复请求 | salt 两个新作用域 | first_turn_prefix 两个新作用域 |
| --- | ---: | ---: | ---: |
| SGLang | 3,328 | 0 / 0 | 2,048 / 2,176 |
| vLLM | 3,168 | 0 / 0 | 0 / 2,112 |

`salt` 在所测后端和用例中隔离了旧作用域，用户正文保持一致。`first_turn_prefix` 在首条 user 内容插入标记，此前的共享 system 仍可能命中。两组实验共 44 条请求成功，实验前后两个引擎各自的容器启动时间一致。缓存验证覆盖所测用例，完整 SWE 并发搜索的缓存与性能效果仍待实测。

## 搜索时长与边界

吞吐初筛可从 10 分钟开始。延迟 P95 参与判定时，15 分钟是本轮更接近 20 分钟的短窗口。按每个试探点计算，15 分钟比 20 分钟少 25% 的发压时间。临近 SLO 时应使用正式 Trial 指标和预设有效样本量复测相邻的通过与失败点。边界复测翻转时记录 `unstable`，执行失败或样本不足时记录 `indeterminate`。

per-user 的 `session-closed-loop` 支持扫 `max_concurrency`，固定 `max_active_sessions` 至少覆盖最高请求并发。两个上限需逐档同步时，分别配置各档。使用 `salt` 的后续搜索应在目标后端核对跨 Trial 的缓存命中，并保持业务阈值、负载和测量口径一致。本轮并发固定为 C8，实际搜索边界、总耗时及最优策略尚未测量。[Sweep 与 SLO 契约](sweep-slo.md) · [此前实机对照](real-serving-cross-tool-validation-2026-11-09.md)

## 本地证据

- `.scratch/per-user-duration-20261110/c8-1200s-02/` 保存本轮配置、服务日志、原始 SSE、SQLite 和 Parquet。`repeat-report.json` 保存三个截点、同正文配对和历史对照。
- `.scratch/per-user-duration-20261110/c8-1200s-01/` 保存上轮 20 分钟运行和 7 条 502 的原始证据。`c8-600s-01/` 保存独立 10 分钟运行。
- `.scratch/per-user-cache-20261110/` 下的 `live-{sglang,vllm}-{pipeline,executor}/` 保存缓存实验的原生 usage、服务计数和请求构造摘要。
