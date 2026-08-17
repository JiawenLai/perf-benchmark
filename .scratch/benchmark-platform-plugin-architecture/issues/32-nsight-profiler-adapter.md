# 32 — 接入 Nsight/NCU Profiler Adapter

**What to build:** 用户可以为显式选择的 Run 启动 Nsight Systems、Nsight Compute 或 CUDA operator trace，并关联结果证据。

**Blocked by:** 21 — 扩展多模态、音频和视频 Protocol 路径; 31 — 接入 Prometheus/系统硬件 Telemetry 插件

**Status:** ready-for-agent

- [x] Profiler 以独立进程、sidecar 或明确隔离窗口运行。
- [x] 记录 profiler 工具版本、CUDA/GPU 环境、采样窗口和命令摘要。
- [x] trace 与 Run/Trial/时间窗关联，不被误计为请求指标。
- [x] profiler 失败不静默伪造指标；失败状态可在 Web/Analysis 中查看。
- [x] 至少一个 profiler trace 可被 Bottleneck Finding 引用。

Evidence: `perf_benchmark.application.profiler` exposes an explicit diagnostic-only
`NsightProfilerAdapter`, validates `nsys`/`ncu` availability and version, freezes a
workload replay identity, starts an isolated subprocess session, bounds output and
artifact metadata, and returns payload-free provenance. `profiler_finding` emits a
trace evidence reference with an explicit unavailable/failed status. Focused coverage
is in `tests/test_profiler.py`.
