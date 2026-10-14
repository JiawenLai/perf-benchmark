# Run 统一观测验证（2026-09-08）

本轮实现 Run 入口、Grafana 原生时间轴与请求下钻。正式事实仍以 SQLite 为准；schema 9 / standard-window-v6、正式指标公式、单位和窗口未改变。标准 Metrics 当前主要持久化 Trial 结果及 comparison/repetition 统计，因此“全部 Trial”逐 Trial 展示；不新增未定义的 Run 总体分位数。

## 功能与部署

- 新增独立 `results serve` 进程；HTTP 正式结果只经过 ResultReader，最多 4 个读取线程、32 个在途/等待读取。Catalog 是 5 秒内存缓存，重启重新发现 SQLite，没有第二个结果数据库。
- 请求每页 50 条；Count 和页数据在同一个 SQLite 读事务内获取。区间筛选为执行区间交集，只返回已提交 Turn；Attempt、画像、指标与不可用原因独立下钻。
- 基础 Observation 和时钟锚点不依赖 Trace。`trace_mode` 默认 `benchmark`，此时没有请求 TraceContext、Header 或 Span，也不加载可选 Trace SDK。
- 修复在途与等待请求共用计数的旧问题，二者独立采样。附加负载快照每秒发送，未增加逐请求 Hook/IPC 或正式事实队列。
- Grafana 11.6.11 与 Infinity 4.0.0 镜像已实际构建。Benchmark/结果查询镜像也已构建；默认 Go proxy 在本机超时，验证构建显式传入 `GO_MODULE_PROXY=https://goproxy.cn`，部署默认值和失败语义未改变。
- Linux 查询容器以只读挂载读取 4 个已保存 Run，未出现读取错误。标准 Compose 将结果查询服务放在同一私有网络，不暴露宿主机端口，部署入口等待服务健康。
- 已替换旧 Dashboard UID 与导航，没有保留兼容跳转。原始报告链接在独立标签页打开；页面明确显示链接可达性未验证，没有原始报告链接时显示不可用。

## 实际 Grafana 验证

原生 Grafana/Infinity/Prometheus/Tempo/Loki 在独立本地容器运行；以下 Mock 数据仅用于交互和采集路径验证，不能代表真实模型或 GPU 的性能。

| 场景 | 证据 |
| --- | --- |
| 两个 Run 同时运行 | `run-4ee7fcca93f7`（基础观测，两个 Trial）和 `run-896fbe7a9ec6`（Trace 开启，取消）；列表同时显示 running |
| 共享目标 | 两个 Run 使用同一 Mock inference/DCGM endpoint，按 Run、实例和 GPU UUID 筛选；PromQL 分别约束 inference/gpu job，避免同 endpoint 的跨 job 重复序列 |
| Trace 开关 | 基础 Run 的 248 次服务端请求均无 Trace Header；Trace Run 的 85 次请求均有 Header；实际 Tempo 下钻能看到 Turn 和两次重试 Attempt |
| 取消与重试 | Trace Run 最终 cancelled，部分已提交请求仍可查看；失败 Attempt 和成功重试分别显示 |
| 缩放与时间交集 | 在原生趋势图拖动框选，所有趋势同步；请求页保留该时段，包含开始于框选起点之前、仍与时段相交的请求 |
| 历史与跨午夜 | `run-test` 为 2020-01-01 23:59:58 UTC 开始的 121 条合成记录；超出诊断保留期仍能分页读取，页 1/2 各 50 条、页 3 为 21 条 |
| 详情返回 | 第 2 页打开 Turn 后返回，保留第 2 页、筛选条件和绝对时间范围；跨午夜 UTC 时区在详情跳转后保留 |
| 空状态 | 未配置、无样本、失败、保留期外、无画像与未生成正式统计分别展示；修复 Infinity 对空 JSONata 结果报错、以及方括号开头表达式被错误解析为空值的问题 |
| Nsight 延迟导入 | `MOCK-delayed-import` 使用当前导入时间进入 Loki，但显示原采集时间；跳转 `diagnostic-ui` 使用 15:39:39.854—15:40:09.854 的独立 Run 时间，采集区间不画入原正式 Run |
| 平台重启 | Observer 已退出，重启平台后仍能读取 8 条负载序列与 50 条采样 Trace，并打开相同 SQLite Run 时间范围 |
| 数据源查询 | 实际 Grafana 对 4 个 Run 的 220 次面板查询全部成功；Tempo 使用原生 datasource proxy search 路由，另外验证浏览器 Trace 表和 Trace ID 下钻；正式结果实际返回基础 Run 10 行、取消 Run 5 行，诊断 Run 0 行，并在浏览器读到具体数值 |

本地证据保存在 `results/run-observation-20260908/`：`grafana-query-validation.json`、`after-platform-restart.json`、`fixture-outcomes.json`、`container-runs.json` 及页面截图。合成历史、Nsight CSV 和 Mock 数据生成脚本同时保留，可复查数据来源。

## 行为检查

最终执行 `uv lock --check`、完整 `uv run pytest`、Go race、针对结果服务/部署/核心行数的补充检查。完整回归为 **828 passed / 13 skipped，371.44 s，无 warning**；最终 28 项结果服务/部署/核心检查全部通过。Ruff 与 `git diff --check` 通过。跳过项需要显式真实服务、数据集性能或平台环境。

Go 命令为 `go test -race ./runtime/goprocess ./plugins/executor/openai_chat/go`，通过（Go 源码未改变，缓存命中）。核心为 8,998 物理行，低于 9,000 行硬门槛（已超过 8,500 行预警线）；应用层 HTTP 查询及具体外部后端读取按既有责任分类单独统计。

结果进程实验基准的共享 semaphore 原先依赖循环 GC 清理，触发 resource tracker 重入警告；现在在子进程及 writer 结束后显式释放共享预算资源并保留最终计数。17 项可靠性测试以 `-W error` 通过。

## 三态性能对照

命令：

```bash
uv run python benchmarks/observation.py --dashboard \
  --concurrency 32 1000 --chunks 64 --rounds 5 --warmup 5 --duration 20 \
  --output results/run-observation-20260908/performance-three-way-final.json
```

同一 native-Go 完整执行路径、同一参考 SSE 服务、64 个输出事件、20 events/s，C32/C1000 各 5 轮，每轮交错执行 none/basic/dashboard。dashboard 模式在独立进程中每 5 秒对真实结果 HTTP 服务发起 Run、Trial、指标、注释、请求和画像分组查询，包含 SQLite/WAL 读取。此项测量结果查询对客户端的干扰；实际浏览器交互已另行验收，不将本项称为完整 Grafana/Alloy 平台同机资源开销验收。

正式配对前停止了测试用 Grafana 平台、浏览器和外部结果查询进程，不并发执行构建或测试。首次试运行误与平台关闭过程重叠，已中止并单独保留在 `performance-three-way.json` / `performance-preflight-abort.json`，不并入最终矩阵。

保留现有判据：RPS 中位变化不得低于 −1%；TTFT/E2E P99 中位变化不得超过 +2%；2000 次配对中位数 bootstrap 的 95% 区间跨过门槛则判 inconclusive。每轮还检查无错误/取消/丢失、队列错误、observer degraded、平均在途至少 95% 并发、event-loop lag P99 ≤10 ms 及参考服务写入增长。所有轮次保留，未选择单次最好值。

30 次运行均无 guard 错误、请求错误或查询失败；最大 event-loop lag P99 为 **3.526 ms**，低于既有 10 ms 门槛。10 次 dashboard 运行共完成 420 次 HTTP 查询，单轮查询周期最大 179.741 ms。

| 并发 | 对照 | RPS 中位变化 | TTFT P99 中位变化 [95% CI] | E2E P99 中位变化 [95% CI] | 判定 |
| --- | --- | --- | --- | --- | --- |
| 32 | none → basic | 0.000% | -0.077% [-2.356%, +0.076%] | -0.028% [-0.031%, +0.022%] | passed |
| 32 | none → dashboard | 0.000% | -0.222% [-2.078%, +3.141%] | -0.014% [-0.029%, +0.055%] | inconclusive |
| 32 | basic → dashboard | 0.000% | +0.088% [-0.197%, +3.062%] | +0.002% [-0.016%, +0.051%] | inconclusive |
| 1000 | none → basic | 0.000% | +0.631% [-2.556%, +7.693%] | +0.002% [-0.085%, +0.009%] | inconclusive |
| 1000 | none → dashboard | 0.000% | +0.081% [-2.818%, +6.738%] | -0.001% [-0.090%, +0.032%] | inconclusive |
| 1000 | basic → dashboard | 0.000% | -0.269% [-7.068%, +5.184%] | -0.005% [-0.018%, +0.030%] | inconclusive |

**性能验收结论：inconclusive。** RPS 与 E2E 全部通过；TTFT 中位变化虽在 +2% 以内，但 5 组比较的置信区间跨过该门槛，不能宣称已证明无干扰。保留本次全部轮次，不修改门槛、不删除异常轮次，也未重复测量直到得到 passed。

| 并发 | 模式 | Host + Executor CPU cores 中位数 | Host + Executor RSS 峰值 MiB 中位数 |
| --- | --- | --- | --- |
| 32 | none | 0.082 | 168.5 |
| 32 | basic | 0.087 | 171.7 |
| 32 | dashboard | 0.081 | 170.0 |
| 1000 | none | 0.538 | 304.9 |
| 1000 | basic | 0.533 | 300.6 |
| 1000 | dashboard | 0.545 | 293.9 |

上表使用基准已有的进程测量窗口：Python Host 与 native-Go Executor CPU 合计除以实际采样时长，RSS 使用两进程的采样峰值合计；不包含 Observer、结果查询进程及外部 Grafana 平台。原始 JSON 保留各进程、队列和清理记录。

## 环境边界

本机 macOS/arm64，实际使用本地 native-Go 客户端及参考服务；Grafana 栈为本地 Docker 验证。没有真实 vLLM/SGLang、DCGM GPU 或 Nsight/CUDA 环境，因此未验收真实跨机器时钟同步、服务端父子 Span、GPU 归因或 kernel 因果关系。24 小时之外的 SQLite 读取有历史夹具验证；没有把旧数据重放到当前时间伪造趋势。
