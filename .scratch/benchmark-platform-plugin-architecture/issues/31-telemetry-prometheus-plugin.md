# 31 — 接入 Prometheus/系统硬件 Telemetry 插件

**What to build:** 将 CPU、内存、网络、GPU 和进程样本作为可选 Telemetry 插件采集，并与 Run/Trial 关联。

**Blocked by:** 22 — 增加有界 WAL 和幂等 Fact ingestion; 30 — 实现单机多 Run Resource Scheduler

**Status:** resolved

- [x] Telemetry Collector 能按 runId/trialId/时间窗采集样本。
- [x] Prometheus 或 OTLP 至少一个 Sink 可用。
- [x] 采样、降采样和丢失数量可见。
- [x] Telemetry 不进入请求计时关键路径。
- [x] 工具版本、采样配置和硬件身份进入 provenance。

## Resolution evidence

Commit `50f7e2d` adds the bounded, diagnostic-only telemetry collector and
Prometheus sink with run/trial/window identity, sampling/drop accounting, and
hardware/tool provenance. `tests/test_telemetry.py` covers collection,
cardinality, backpressure, sink behavior, and failure diagnostics without
entering the measured request path.
