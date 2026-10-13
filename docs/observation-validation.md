# Observation 验证记录（2026-09-05）

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

## 结论

本文件保留开发阶段的短窗口验证。合入后的 90 轮对照与 15 轮原有 guardrail 已完成，
最新结论为 **性能验收未通过**，详见 [合入后性能验收](observation-acceptance.md)。

功能闭环已实现；**性能整体验收为 inconclusive，不是 passed，也不能声称零开销**。
请求测量公式、窗口、统计分母和 unavailable 合同仍为 standard-window-v4。
SQLite 使用 schema 7 / observation-v1，无旧格式兼容或迁移。

核心生产源码为 **7,989 物理行**，包含 Observation Host、进程入口、SDK 消费端和公共 support。
原有 8,000 行硬门槛和性能测试门槛未修改。为控制规模，收敛了 Coordinator 生命周期/
结果收尾、冻结快照与共有参数验证等重复机制，不将公共实现放入具体 Plugin。

## 功能验证

- 新增 Observation、Engine 时间边界与核心行数检查：55 passed。
- 已验证独立进程在 Trial 运行期间读到已完成 Turn，导出实际 OTLP protobuf。
- 覆盖一次 503 重试、稳定 Trace/不同 Attempt 身份、成功收尾和取消时部分结果。
- 验证 result.ready 先于 release；人为增加解码/释放延迟不改写传输完成时间。
- 子进程被终止后，Run 继续执行且能提交成功结果；端口冲突在发压前失败。
- 验证游标绑定数据库、短事务分页、回滚、终态幂等/冲突、重启重建和无重复计数。
- 验证 Trace 队列包含 in-flight 批次的有界性、阻塞导出不阻塞读取、IPC 满时跳过。
- 关闭 Observation 不加载可选 SDK，不创建进程、socket 或采样探针。
- 全量回归及标准组件联通结果见本文件末尾的最终检查记录。

## 性能对照方法

基线是提交 `0c31a332131973d4ed02aab52969a3c8f4ac0330` 的独立源码快照。
每次子进程显式设置对应源码目录的 PYTHONPATH，防止 editable install 误用当前代码。
三组使用同一个依赖环境：macOS 26.6.2 / arm64，Python 3.12.9，10 CPU；
aiohttp 3.14.1、orjson 3.12.0、uvloop 0.22.1。

- baseline：重构前代码；off：当前代码、Observation 关闭；on：当前代码、默认 Observation。
- 共 60 轮，4 个场景 × 5 组成对实验 × 3 个变体；轮内交替执行顺序。
- 常规输出：C=32/256/1000，64 个输出事件，20 events/s/request。
- 较长输出：C=32，256 个输出事件，80 events/s/request。事件不是模型 token。
- 每轮独立 source/client 进程，warmup=2 秒，measurement=6 秒；请求按既有规则 drain。
- 对照期间不运行 pytest、构建或容器启动。保留全部单轮，不挑最好结果。
- 使用配对相对变化的中位数；另记录 2,000 次固定种子 bootstrap 的 95% 区间。
  区间跨越验收阈值时报告不确定；基线硬门槛失败时不比较性能优劣。

6 秒窗口是本次实际执行的验证配置，不是完整长时间容量验收。低吞吐场景的请求计数有明显
离散性；吞吐中位变化为零不能单独证明工具最大吞吐无回归。脚本默认使用 5 秒预热、20 秒窗口。

### 中位相对变化

正数表示变大；吞吐要求 ≥−1%，延迟要求 ≤+2%。

| C / 输出事件 | 对照 | 吞吐 | P99 TTFT | P99 E2E | 结论 |
| --- | --- | ---: | ---: | ---: | --- |
| 32 / 64 | baseline → off | 0.00% | +2.70% | −0.02% | inconclusive |
| 32 / 64 | baseline → on | 0.00% | +1.69% | −0.04% | inconclusive |
| 256 / 64 | baseline → off | 0.00% | +3.60% | +0.03% | inconclusive |
| 256 / 64 | baseline → on | 0.00% | −1.70% | −0.07% | inconclusive |
| 256 / 64 | off → on | 0.00% | −2.24% | −0.10% | 本场景通过 |
| 32 / 256 | baseline → off | 0.00% | −4.34% | +0.03% | 本场景通过 |
| 32 / 256 | baseline → on | 0.00% | +1.05% | −0.06% | inconclusive |
| 32 / 256 | off → on | 0.00% | +3.29% | −0.04% | inconclusive |
| 1000 / 64 | 三组 | 不用于验收 | 不用于验收 | 不用于验收 | 三组均过载 |

C=32/256 的各轮基础门槛通过，但 TTFT 配对区间存在跨越 +2% 阈值的情况。
长输出某轮 on/off 的 TTFT 相对变化约 +64.51%，该异常样本完整保留，没有删去。
不能用多数轮的中位数掩盖这类尾部波动。

C=1000 三组每轮均出现 `BatchWriterOverloaded`，同时不满足 loop-lag/在途请求门槛。
loop-lag P99 的五轮中位值：baseline 14.34 ms，off 16.03 ms，on 23.37 ms，
均超过既有 10 ms 门槛。这既不证明 Observation 合格，也不能把旧基线故障归因于本次改动。

### 原始数据与复现

以下 gzip 文件保留所有单轮指标、异常、环境、队列、成对变化和区间；on 还保存收尾时的
Prometheus 诊断快照。快照不是完整 CPU/RSS 历史，也不是严格测量窗口平均值。
这些是开发性能对照报告，不是额外的生产 Run 结果格式。

- [常规输出的 45 轮](../benchmarks/reports/observation-comparison-8502.json.gz)
- [较长输出的 15 轮](../benchmarks/reports/observation-long-comparison-8502.json.gz)

```bash
uv run --extra observation python benchmarks/observation.py \
  --baseline /absolute/path/to/pre-change-source \
  --output /tmp/observation-new-report.json
```

## 尚未达到或尚未验证的验收项

- 在基线有效、噪声足以分辨 1%/2% 阈值的环境中完成整体验收；应增加窗口/轮数，
  并针对 C=1000 的既有过载单独定位，不能放宽门槛。
- 完成请求到观测更新 P95 ≤5 秒的饱和负载验收；当前只证明运行中可见性。
- Observer 慢消费/退出已有功能故障测试，但未完成这些故障下的完整多轮性能矩阵。
- 既有全场景 performance_guardrail 是显式 opt-in，普通全量 pytest 不代表它通过。
- 真实 vLLM 父子 Span、服务端 tracing 开/关开销尚未验证；本地没有可用 vLLM 服务。
  不能用 mock OpenAI 服务、Ollama 或 Collector 接收成功代替此结论。

## 最终检查

- `uv lock --check`：通过（68 packages）。
- `uv run --extra observation pytest -q`：519 passed、11 skipped，164.19 秒，无 warning。
- 最后更新的跨进程 E2E 文件重新执行：2 passed（34.24 秒）。
- `PERF_BENCHMARK_REAL_E2E=1 ... tests/e2e/test_openqa.py -m real_e2e`：
  2 passed、2 deselected，80.37 秒；实际 Ollama qwen3.5:0.8b，streaming/non-streaming。
- Ruff、compileall、diff check、core size：通过；核心 7,989 行。
- Compose config：通过。Collector 0.123.0 / Tempo 2.7.2 已实际启动并通过 readiness。
- `PERF_BENCHMARK_OBSERVATION_STACK=trace ... tests/observation/test_e2e.py`：
  2 passed（34.66 秒），在真实 Collector 接收后按持久化 Trace ID 从 Tempo 查询到 Span。
  请求端仍是 mock OpenAI 服务；测试完成后清理本次专用容器及测试 Trace 卷。
- Prometheus/Grafana 镜像下载缓慢，本次停止全栈拉取；没有声称其部署、抓取或面板联通通过。
