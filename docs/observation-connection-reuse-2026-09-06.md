# Observation TTFT：HTTP 连接复用修复（2026-09-06）

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

## 问题与根因

前一次 pipeline 三方对照固定 15 轮中，旧基线 → 开启 Observation 的 TTFT P99 配对变化中位数为 -1.052893%，95% bootstrap 区间为 [-4.392592%, 2.104543%]，跨过 +2% 门槛。该记录保留在 `pipeline-boundaries-c2c3037.json.gz`，不覆盖旧结果。

Go 执行器在解析到完整 `[DONE]` 后退出 SSE reader，立即关闭 response.Body。协议结束并不保证 HTTP EOF 已被读取；Go 标准 HTTP transport 要求读完响应体再关闭，才可能复用连接。新建连接的尾部开销使 TTFT 波动，两种 Observation 模式都受影响。

来源：[Go net/http Response](https://pkg.go.dev/net/http#Response)、[Go client 实现](https://go.dev/src/net/http/client.go)。

## 因果诊断

仅在临时源码副本中添加 httptrace 与合成 fixture 时间线。诊断信息只有合成请求 ID 和单调时间，不含正文、凭据；生产路径无新增逐请求追踪。

| 阶段 | 测量轮数 | 每轮请求数 | 连接复用数 | 取连接 P99 范围 |
| --- | ---: | ---: | ---: | ---: |
| 修复前 | 6 | 6,000 | 4,364–4,504 | 0.164–5.299 ms |
| EOF drain 因果实验 | 4 | 6,000 | 6,000 | 0.0145–0.0200 ms |

诊断原始数据、客户端列定义及插桩源码保存于 `benchmarks/reports/http-connection-reuse-diagnosis-c2c3037.json.gz`。这是定位实验，不作为正式验收；实验版 drain 尚未包含最终的 100 ms / 64 KiB 清理上限。

## 最终实现

成功请求先冻结协议终态与原始完成时间，再通过原始 response.Body 丢弃尾部并关闭。清理最多读取 64 KiB、等待 100 ms，同时服从原有请求 deadline 与父级取消。未到 EOF 则关闭连接；不新增配置、后台 drain 队列或 goroutine 池。失败和取消请求直接关闭。

清理不经过 timedReader，不生成 samples，不修改 TTFT、E2E、ITL、TPOT 或 SQLite schema。清理可能占用当前 Attempt worker 最多 100 ms，因此正式验收同时检查吞吐与并发。协议完成后的清理超时或取消不改写请求事实。

初版仅使用请求 deadline，全量测试发现服务端保持 HTTP 消息不结束时 Run 会等待过久；已用上述独立清理上限修正，原有不等待服务端 EOF 的 E2E 测试保留。

回归测试覆盖：HTTP EOF 延迟时两个成功请求复用同一连接、EOF 延迟不进入完成时间、请求 deadline、父级取消及清理上限均能终止读取且保留成功事实。连接复用测试在旧实现上失败（2 条连接），在修复后通过（1 条连接）。

MetricsRuntime / SaverRuntime 直接绑定已有 writer 的 close 与诊断能力，去掉纯转发方法；Go HTTP 不再重复保存 transport。公共能力与资源所有权不变，核心行数门槛保持 9,000。

## 正式性能验收方法

固定 15 个三方配对轮次；旧基线 / 修复后 Observation 关闭 / 修复后 Observation 开启交错运行。C1000、64 chunks、20 chunks/s、warmup 5 s、测量 20 s。全部样本保留，不按结果追加轮次。

沿用原 harness、fixture、bootstrap 和门槛：吞吐不下降超过 1%，TTFT / E2E P99 不增加超过 2%，区间跨门槛判为不确定；loop lag P99 ≤10 ms，实际并发 ≥95%，核心事实与 writer 不得出错。性能期间停用本地六个观察平台容器，测试结束后恢复。

执行命令：

```bash
uv run python benchmarks/observation.py \
  --baseline "$(cat /tmp/pipeline-contract-baseline-path)" \
  --output /tmp/http-connection-reuse-acceptance-20260906.json \
  --concurrency 1000 --chunks 64 --rounds 15 --warmup 5 --duration 20 --rate 20
```

基线副本路径：`/var/folders/yv/xypbjvy50zj361zgcb29kp400000gn/T/pipeline-contract-baseline-vel2tkld`。
共同 fixture SHA256：`e21d247072b977ed3526e9fdee8d7118f4ed4cb77d21f745c65011ffad871bf5`。
诊断归档 SHA256：`b76ad19f5988f1c70b369f1893e1599ff72749321be5ed4f55859b9041298104`。

| 对照 | TTFT P99 配对中位数 | 95% bootstrap 区间 | E2E P99 配对中位数 | 判定 |
| --- | ---: | --- | ---: | --- |
| baseline → off | -8.5233% | [-10.3136%, -3.9725%] | -0.1365% | passed |
| baseline → on | -8.4480% | [-10.0592%, -4.0323%] | -0.1051% | passed |
| off → on | 0.0721% | [-0.1285%, 0.4223%] | 0.0016% | passed |

固定 45 次运行全部有效，吞吐均为 300 requests/s，最高 loop lag P99 为 3.092167 ms。三组对照的吞吐、TTFT 与 E2E 全部通过，且均无跨门槛区间。原先 baseline → on 的不确定项在此负载下已消除。

正式原始报告：`benchmarks/reports/http-connection-reuse-acceptance-c2c3037.json.gz`。SHA256：`4a6afbaa8af847d4bec254c0a623bb4ac9c6edf490135193fefc84a23b868f68`。完整保留每轮指标、护栏、源码 hash、stderr 和判定结果。

本次结论限定于所测 C1000 / 64 chunks / 本机合成服务场景，不外推为所有负载或远端服务零开销。


## 行为验证

- `uv lock --check`：通过。
- `uv run pytest -q`：568 passed、13 skipped，239.35 s，无 warning。
- `PERF_BENCHMARK_REAL_E2E=1 uv run pytest -q tests/e2e/test_openqa.py -m real_e2e`：2 passed。
- `go test -race ./runtime/goprocess ./plugins/executor/openai_chat/go`：通过。
- Pyrefly：0 errors；相关 Ruff 与 `git diff --check`：通过。
- `PERF_BENCHMARK_OBSERVATION_STACK=1 uv run --extra observation pytest -q tests/observation/test_stack.py`：2 passed，11.14 s。
- 六个观察平台服务已恢复，所有 readiness / health 端点返回 HTTP 200，临时 engine / GPU / profile targets 均恢复为空。
- 未提交或推送；原有工作区变更保留。
