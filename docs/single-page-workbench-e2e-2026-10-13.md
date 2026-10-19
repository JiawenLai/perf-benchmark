# 工作台与 Grafana 同页动态端到端验证

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

2026-10-13。用户明确允许 Mock OpenAI 服务。本轮验证动态启动、正式结果、运行中刷新、比较、取消和真实客户端 Trace 的完整功能链。修改未 commit/push。

## 页面与部署

工作台的「测试结果 / 监控与排查」在一个页面切换；请求详情的 Turn 和 Attempt Trace 也在页内打开。实际点击、登录和返回时，外层工作台地址保持不变，浏览器始终只有一个标签；返回结果或请求详情后 iframe 数量为零。以下动态功能验收记录在随后文案调整之前完成，原截图与日志保留当时的标签。

标准部署由 Nginx 统一发布入口，`/` 转交 results，`/grafana/` 转交 Grafana。两者仅在容器网络内暴露，`WORKBENCH_PUBLIC_URL` 定义公开 origin。Grafana 保留登录与默认 Cookie 策略。根 README、deploy README、环境变量示例、user-guide、workbench 和 run-observation 文档已同步。之前的静态 fixture 验证见[同页验收记录](single-page-workbench-validation-2026-10-13.md)。

## 实际环境与路径

使用仓库现有 [Go SSE fixture](../benchmarks/client_saturation_server.go)，64 个输出事件、20 事件/秒，随机隔离端口；接口为 `/v1/chat/completions`，模型名 `benchmark`。采用已有 OpenQA 本地数据与 `repository/tokenizer/qwen3-5`，并发为 1，成功 Run 各执行 20 个 Session，取消 Run 目标为 100。Observer 开启 Trace，采样率为 1。

```text
真实浏览器启动 / 取消
  -> 应用控制 API -> 独立生产 CLI -> 八个 Stage
  -> Rust HTTP -> Mock OpenAI SSE
  -> Metrics -> SQLite Saver -> 封存 Parquet -> ResultReader
  -> 工作台正式结果 / 分页 / Compare

Observer -> Alloy -> Tempo / Prometheus
  -> 生产 Grafana datasource 与看板
  -> 同源 Nginx -> 工作台内嵌 Grafana
```

测试公开入口为 `http://127.0.0.1:61327`；Mock 为 `http://127.0.0.1:62013`。控制入口只对本轮隔离配置目录启用，标准只读结果部署未开放启动权限。使用缓存 observation 镜像作为平台运行环境，挂载当前生产配置、启动脚本、导航 helper、看板和 Nginx 配置；工具 CLI 与结果 API 使用当前工作区代码。

Grafana、Alloy、Prometheus、Loki、Tempo、Pyroscope、结果 API 与网关均实际启动。平台健康检查、Tempo ingest/query、Loki push/query、Prometheus 五个平台 scrape target 均通过。平台 smoke 的合成记录与下述实际 Run 记录分别留证。

## 动态 Run、比较与取消

| Run | 正式 ID | 执行时间 | 已持久化 Turn / Attempt | 正式终态 | 实际输出事件 |
| --- | --- | ---: | ---: | --- | ---: |
| A | `run-6a058a26a71a` | 64.859 s | 20 / 20 | 20 succeeded | 1280 |
| B | `run-6dd97969ad9a` | 64.803 s | 20 / 20 | 20 succeeded | 1280 |
| 取消 | `run-b3c338eb8471` | 153.592 s | 48 / 48 | 47 succeeded、1 cancelled | 3051 |

三次均通过真实页面选择 YAML、点击启动，产生独立 CLI 进程及正式 Run ID。A 在运行中读到 12 条已提交请求，结束后为 20；B 的真实请求表 DOM 行数和精确 total 同时从 19 增至 20。取消 Run 页面实际观察到 0、2、3、5 条已提交请求，随后继续执行；页面点击取消后显示 `cancelled / partial`。这些动态观察没有替换 API 响应。

A/B 的 Compare 通过页面选择各自 `trial-1`、TTFT/P99/overall、lower，阈值留空。结果为 `difference_only`，数值分别为 0.053913292 s 和 0.053155625 s；26 个条件的 `changed=false`。部署、cache、quantization 等条件未声明，且 `validity_not_requested`，因此保留 `directly_comparable=false`、`load_qualified=[false,false]`。这是比较功能验证，不据此宣称性能提升。Run 范围没有该分布指标时，后端仍明确返回 `metric_unavailable`。

取消 Run 的 typed TrialFact 为 offered Sessions=50、admitted/completed Sessions=48，终止原因为 `user_cancelled`。目标 100 中未 admitted 的 52 个 Session 没有被持久化为失败请求；已持久化 pending/failed Turn 均为零。CLI exit code=1 表示未 succeeded，正式 Run 和 Trial 状态为 cancelled。Mock 服务总请求数为 0→20→40→88，取消产生一次实际连接中断。

最后被取消的 Attempt 已收到 HTTP 200 和 43 个实际输出事件，随后中断。TTFT/E2E 有实测值，usage 为空；output tokens、TPOT、prefill/decode throughput 保持 `usage_not_reported / unavailable`，没有把输出事件数当 token 或补零。其 Trace ID 为 `cca539152ba3c89a705c20a2de372a90`。

## 正式结果与诊断一致性

- A/B 各 20 份成功请求的 Mock usage 为 prompt=8、completion=64、total=72；正式 token 来源为 `server_usage`，计时事件顺序正确。
- 三份 Run 的 SQLite 与封存 Parquet 全部文件 hash、schema、row counts、源身份和 revision 一致。永久 summary、summary records、全部 Turn/Attempt 分页与 SQLite 逐值 fingerprint 一致；实际读取路由为 ArchiveReader。分页大小为 7，穷尽全部记录且无重复身份。
- A/B 八个 Stage 均 completed；取消 Run 的 executor/scheduler 为 cancelled，其余为 completed。部分结果同样完成封存。
- 实际 Grafana Infinity 查询 A 的 Run 返回 1 行、正式统计 17 行、TTFT 趋势 7 个桶。客户端 CPU/RSS 查询返回真实 Observer 样本；Run 的 Tempo 搜索返回 20 条实际 Trace。
- A/B 的抽查 Trace 各含 `benchmark.turn`、`benchmark.attempt`、`benchmark.output_events` 三个实际 Span，输出 Span 各含 64 个事件。取消 Trace 同样含三个 Span，Attempt 为 cancelled，输出事件为 43，usage token 属性缺失。所有抽查均没有 SERVER Span。
- Observer 在 A/B 各导出 60 个 Span，取消 Run 导出 144 个 Span；均 complete=true、dropped=0、failures=0。结束后 discovery target 正常删除。

## 验证发现并修复的问题

原 Trace 链接使用旧 `left` 状态，缺少当前 Grafana 原生查询 datasource 等字段。真实页面登录和 Explore 文档可以打开，但没有实际 Span；严格浏览器回归因此失败。仅将后端 query type 改为 `traceId` 能令 datasource API 返回数据，仍不能修复页面自动查询。

通过 Grafana 11.6.11 原生界面输入实际 Trace ID，取得可再次自动打开的 `schemaVersion=1&panes` 状态后，正式链接改为该原生契约：pane/query datasource、Trace ID、真实请求时间范围；保留原生 `traceql` 查询类型，由 Grafana datasource 识别 Trace ID。删除旧 `left` 契约，没有兼容层。前端将用户显式选择的时间范围写入 pane.range，同时保留 Run、Trial、时区。无 ClockAnchor 的记录保留 Trace 身份和可查询链接，不伪造 Unix 时间范围，由 Grafana 使用原生默认范围。

修复后的实际产品按钮自动显示三个 Span。Turn Trace、返回请求详情、Attempt Trace、再次返回均验证通过；新回归要求可见 `benchmark.attempt` 与 `benchmark.output_events`，不接受只打开文档或只返回 HTTP 200。

另一个页面问题是空指标图显示 Plotly 的默认「2000 年」坐标。现在只有正式 available 且时间/数值有效的点才创建 Plotly；没有已提交数据时显示明确状态，有 unavailable reason 时保留原原因。实测零值仍绘制，不可用点保持 gap。取消 Run 实际显示三个有数据图和一个明确空状态，没有伪造坐标。

## 检查结果

| 检查 | 结果 |
| --- | --- |
| 完整 pytest | 1353 passed、47 skipped，325.63 s；errors/failures=0，无 warning |
| Trace projection、结果服务与时间线相关 pytest | 30 passed |
| 前端单元测试 | 18 passed，包含真实零值、不可用 gap 与空图行为 |
| TypeScript、Prettier、生产前端 build | 通过 |
| 冻结数据浏览器回归 | 8 passed，0 skipped/flaky，包含实际 CLI 启动/取消及五分钟刷新 |
| 实际产品 Trace 按钮 | 两个独立验证浏览器均通过 Turn/Attempt Span、单标签、返回卸载检查 |
| 真实已提交 Run 的自动 Trace 回归 | 1 passed，5.1 s；实际 Turn/Attempt Span 可见，两次返回均卸载 iframe |
| `uv lock --check`、相关 Ruff、diff whitespace | 通过 |

五分钟刷新实际最大并发查询为 4；所选六个指标面板有五个具备正式数据的 Plotly，另一个为空状态。六个采样点中图数为 5、数据点为 9，均不增长；DOM 在一分钟后稳定为 7504 个节点。隐藏页面暂停查询，终态停止周期查询。该项验证刷新与资源边界，不构成真实发压性能资格。

完整测试日志见 [pytest 原始记录](../benchmarks/reports/workbench-e2e-pytest-2026-10-13.log.gz)。

[动态 E2E 证据包](../benchmarks/reports/workbench-e2e-evidence-2026-10-13.tar.gz)含 47 个允许列表文件：正式结果审计、平台与实际 Trace、浏览器日志、启动说明、清理记录及逐文件 hash。凭据扫描零匹配，没有保留原始 SQLite/Parquet/details 的永久副本。隔离容器、网络、volume、浏览器和凭据已清理，Colima 恢复 stopped，Docker context 恢复 default。

## 首次使用文案调整

用户指出「Grafana 诊断」及其他术语不直观后，入口改为「测试结果 / 监控与排查」，导航为「测试记录 / 结果对比 / 启动测试」。页面说明可查看哪些数据、首次监控登录的账号来源、无配置与只读部署的下一步。

Run/Trial/Turn/Attempt 分别以「测试任务 / 测试轮次 / 请求 / 执行记录」解释。指标、统计范围、状态、表头、比较条件及不可用原因提供中文用途；TTFT/TPOT/E2E 和 P99 有说明。请求 ID、公式版本、精确计时及错误码在高级详情保留。默认指标表六列；比率以带单位的百分数展示，原始值仍可核对。已有轮次信息用于图例名称，原曲线分组、点数和坐标不变。

文案改后前端单元测试 19 passed；新增行为回归确认中文选项仍提交原 `last30s` 参数。七项冻结数据浏览器行为检查均通过，包括百万请求分页的精确身份、实际图表值、晚返回隔离、比较范围、只读部署和实际 CLI 取消。两项首次运行因测试仍定位旧按钮文字失败，更新精确选择器后 2 passed；其余 5 项未受影响，不放宽事实断言。API、请求参数、统计公式及 iframe 生命周期未修改。

文案后的完整 pytest 曾与真实 CLI 浏览器用例并行执行，出现一次封存故障注入失败：存在其他 writer 时，既有全局租约会延后封存，故测试没有进入注入点；同一结果稍后自动封存。该用例单独 1 passed，同文件 5 passed/2 skipped。停止并行运行共享 writer 租约的验证后，串行完整回归 **1353 passed、47 skipped，286.93 s，无 warning**；没有修改生产封存逻辑或放宽门槛。[最终串行日志](../benchmarks/reports/workbench-ui-copy-pytest-2026-10-13.log.gz)。

[文案验证原始记录](../benchmarks/reports/workbench-ui-copy-checks-2026-10-13.tar.gz)保留失败与最终通过的完整回归、两个旧选择器及其复测、单例/同文件封存复验和生产前端构建日志。文案后的页面视觉检查采用既有冻结 fixture，与前面 Mock OpenAI 的动态事实记录区分；测试服务和浏览器验证后关闭。

## 验证边界

本轮是用户授权的 Mock OpenAI 功能端到端验证，走实际生产执行、正式持久化和诊断平台。Mock 返回的 usage 不证明模型 tokenizer 或真实模型性能。没有 vLLM/SGLang、GPU、服务端 SERVER Span 或生产容量结论；工作台保留对应的缺失证据状态。Loki smoke 和 Alloy 自身 profiling 证明平台可用，没有将其声称为应用服务日志或模型/GPU profile。

本轮没有重跑原 180 次性能矩阵，不继承其性能资格。完整当前生产 Docker 镜像构建仍受本机 ARM/VZ 中 cryptography/OpenSSL SIGILL 阻塞；已观察到 SVE/SVE2 能力与指令执行不一致，未修改 CPU mask、依赖锁或 VM 配置。精确锁定版本的 amd64 小型 import/hash probe 通过，不能替代完整生产镜像 build/run 验收。该阻塞是 2026-10-13 当轮记录。当前镜像在 aarch64 上仅当 `sve-probe` 的 `cntb` 失败时设置 `OPENSSL_armcap=0`，见[用户手册 7.1](user-guide.md#71-宿主机前置)。

依项目 TypeSafe skill 复核，适合智能判断的机会是从诊断证据中选择相关事实并生成有依据的解释；确定的 URL 契约、Trace 身份、usage、计时、状态和指标公式继续由代码负责。本轮没有新增 AI 依赖或把判断放入测量路径。这项边界取舍参考了 [TypeSafe building guide](https://docs.typesafe.ai/concepts/how-to-build-with-system-one.md)。

## 复验入口

Mock 服务可用 `go run benchmarks/client_saturation_server.go -chunks 64 -rate 20` 启动，首行输出随机监听 URL。根据自己的本地数据、tokenizer、结果目录和隔离观察平台调整留存 YAML，再在启用配置根目录的工作台启动，或使用 `uv run --extra observation perf-benchmark run <yaml>`。

实际 Trace 浏览器回归位于 [workbench.spec.ts](../frontend/tests/browser/workbench.spec.ts)，显式设置 `WORKBENCH_TEST_URL`、`WORKBENCH_TRACE_TEST_RUN_ID`、`GRAFANA_TEST_USER`、`GRAFANA_TEST_PASSWORD`，执行 `npm run test:e2e -- --grep 'real committed Trace'`。凭据通过临时环境传入，留存证据不含密码或 Cookie。
