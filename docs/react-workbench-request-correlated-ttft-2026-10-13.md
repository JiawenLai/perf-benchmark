# TTFT 逐请求关联诊断

> 本文引用的 `benchmarks/reports/` 原始证据仅在拥有对应本地或制品存储产物时可访问；Git 保留文字结论与精简摘要。保存规则见[Git 文件管理](git-tracking.md)。

Request ID: `baeac7c8-63fc-49de-b934-38029d34780f`。

承接 [验收续查](react-workbench-followup-2026-10-13.md)。本轮完成客户端原计时事实与服务端内容首写的逐请求关联；未改正式计时、指标、分页或归档语义，未 commit/push。

## 结论与边界

剩余 TTFT 波动来自不同阶段，不能统一归为工作台开销或纯服务端调度：

- 短输出的部分高尾请求，主要延迟发生在服务端已完成内容首写与 Flush 后、客户端应用取得内容 bytes 前。
- 部分长输出高尾请求，主要延迟发生在原客户端开始计时到 Go handler 进入之间。
- 另有轮次直接观测到服务端首次输出定时唤醒迟滞，工作台轮次也出现过。

这实现了服务端等待/首写与客户端接收侧间隔的区分，但没有直接观测 socket 首字节发送、内核收包或线程 CPU 栈。进入 handler 前还包含连接获取、TCP/HTTP 与服务端接收调度；首写后的间隔还包含 Flush、本机传输和客户端原始内容读取调度。不能把它们全部称为 Python CPU 或 React 开销。

原 180 次非仪表化矩阵仍为 **29 passed / 7 inconclusive**。本轮诊断不替代其结果，也不降低门槛。

## 实现：复用原始测量，不移动计时点

新增 `benchmarks/request_correlation.py` 和 `request_correlation_server_test.go`；在 `client_saturation.py` 增加显式 `--correlate-requests`。仅支持本次 full、正常流式、无故障 fixture；每侧上限 20,000 个诊断记录，溢出、身份重复/缺失、时间反序与样本不一致均明确报错。

客户端只在诊断包装器中增加不含正文/凭据的 `X-Benchmark-Diagnostic-Id`，标识 Turn/Attempt；原请求正文不变。执行返回后复制原事实，既不添加原生收流计时点，也不改写 AttemptResult。

服务端使用 Go 标准 `net/http.ResponseController` 包装 Writer，调用**未经修改的原 Go `fixture.complete`**。通过独立 opt-in test binary 启动，普通 Go 测试默认跳过该常驻服务。原 `client_saturation_server.go` 字节与 HEAD 一致。

实际关联点如下：

| 点 | 含义 | 所有权 |
|---|---|---|
| t0 | 原 `started_ns`，连接获取之前 | 原 Rust 正式事实；不是 socket 首字节发送 |
| t1 | 服务端 handler 进入 | 诊断 wrapper |
| th | HTTP header Flush 返回 | 诊断 wrapper |
| tr | 空内容 role 事件 Write 进入 | 诊断 wrapper |
| t2 | 第一个非空内容事件 Write 进入 | 诊断 wrapper |
| tf | 该内容事件 Flush 返回 | 诊断 wrapper |
| t3 | 原 `first_output_ns`，Rust 取得该内容的原始 bytes | 原 Rust 正式事实；早于 framing/协议解析 |

`t3` 不是 Python await 返回时间、SSE 空角色帧、网卡或内核收包时间；`t3 < tf` 是合法情况，测试明确保留。正式 Native/Python 时间域校验未变；诊断在负载前后各进行五次 Go 时钟区间检查，不通过时停止，不用墙钟或补零掩盖。

每个请求精确满足：

```text
原 TTFT = (t1 - t0) + (t2 - t1) + (t3 - t2)
```

本 fixture 首内容计划延迟为 50 ms。原目标时间位于 header Flush 返回与空 role Write 进入之间，因此实际首次截止时间处于 `[th+50ms, tr+50ms]`。服务端唤醒迟滞也给出上下界，不能把近似值冒充新增的正式计时点。各次 cohort 的截止时间区间宽度 P99 最大 **0.333 μs**。

客户端与服务端在同一主机使用既有共同 monotonic 时间域；本方法不直接适用于跨机服务时钟。

## 40 次同条件诊断

C1000、64/256 chunks、rate=20、warmup=5 s、duration=20 s；none/basic/dashboard/workbench 四种模式，每形状五轮，顺序轮换。所有模式使用相同当前代码、同一 native 和诊断 binary。没有启用 Trace SDK、cProfile、丢弃结果或放大队列。

短、长输出正文分别与原 180 次矩阵对应形状的 SHA 一致；输出长度改变 `max_tokens`，因此按形状核对正文 SHA，不能要求两种长度的 SHA 相同。

共 **200,000 个请求**无缺失地关联，原验收开始窗口内的成功 TTFT cohort 共 **140,000 个样本**。每次诊断重新派生的整个 TTFT 排序向量与原 `Result.ttft` **逐值相等**，不是仅核对一个 P99。它验证原 benchmark 验收窗口，不能借此重定义 Run/Trial 的其他正式统计窗口。

40 次原 guard 全通过；无重复身份、丢失、反序、容量溢出或 cohort mismatch。诊断 header、时钟调用和记录仍有开销，故这些是**仪表化诊断**，不作为优化后性能资格证明。

## 同一批尾请求的分段贡献

每轮将成功开始窗口样本排序，取原 P99 排名及之后的请求；短输出每轮 60 个、长输出每轮 10 个。下面汇总对应五轮的同一批尾请求：短输出每模式 300 个，长输出每模式 50 个。

表内均为这些尾请求的**平均耗时**，逐行三个阶段之和等于平均 TTFT；不是独立 P99 的差，也没有把若干中位数相加。原 P99 仍另行保留于原始报告。

| chunks / 模式 | 尾部平均 TTFT ms | 开始→handler ms | handler→内容首写 ms | 内容首写→客户端内容读取 ms |
|---|---:|---:|---:|---:|
| 64 / none | 54.785677 | 1.563607 | 50.720017 | 2.502053 |
| 64 / basic | 52.900711 | 1.080175 | 50.857237 | 0.963299 |
| 64 / dashboard | 54.397389 | 1.163139 | 51.415892 | 1.818357 |
| 64 / workbench | 54.345244 | 2.229607 | 50.852745 | 1.262892 |
| 256 / none | 54.032445 | 2.340178 | 50.430680 | 1.261588 |
| 256 / basic | 54.733021 | 3.895392 | 50.795995 | 0.041633 |
| 256 / dashboard | 54.000633 | 2.793548 | 50.891538 | 0.315548 |
| 256 / workbench | 54.128772 | 1.961642 | 51.135053 | 1.032077 |

handler→首写包含原 fixture 有意设置的 50 ms，不等于服务端纯调度成本。工作台两种长度的尾部平均首写/Flush 耗时分别为 **0.071546 / 0.021757 ms**；相应平均首次定时唤醒迟滞区间分别为 **[0.697529, 0.697717] / [0.827630, 0.827783] ms**。以上仍是对应尾请求的诊断值，不改写任何正式指标。

代表性高尾轮次展示了不同来源：

| 形状 / 模式 / 轮次 | 原验收 TTFT P99 ms | 同批尾请求中的主要观测 |
|---|---:|---|
| 64 / none / 4 | 58.071459 | 首写→客户端读取平均 9.000912 ms；首写/Flush 仅 0.003107 ms；唤醒迟滞约 0.0338 ms |
| 64 / dashboard / 2 | 54.557417 | 首次唤醒迟滞约 5.8286 ms，首写后读取间隔约 3.3553 ms |
| 64 / workbench / 2 | 53.405416 | 开始→handler 平均 3.523947 ms；不能全部归到客户端 CPU |
| 256 / basic / 5 | 58.490500 | 开始→handler 平均 7.611492 ms |
| 256 / workbench / 4 | 56.104292 | 唤醒迟滞约 3.6454 ms，首写后读取间隔约 2.3169 ms |

因此，当前不能以“优化 Go timer”解决所有尾部，也不能以减少 React 查询作为已证实修复。接收侧和连接/进入 handler 前路径值得进一步拆解；本轮没有证据支持移动正式收流时间戳或修改统计窗口。

用原 `compare` 计算本轮五轮诊断配对，仅 **1 passed / 11 inconclusive**，未用仪表化数据把原七项改判通过。原吞吐 −1%、TTFT/E2E +2%、loop lag 10 ms、在途 95% 及所有 guard 原样保留。

## 冻结数据与回归

继续使用 `/tmp/perf-query-optimization-20261012`，不 `--build`、不生成数据、不改索引或重新封存：

- **72 个 SQLite/Parquet 文件 SHA 不变**。
- 通用 Reader 的 **65 项结果 fingerprint** 与原 reference 一致；HTTP 固定 **4 s** 门槛通过。
- 百万级分页边界的 **14 项结果 fingerprint** 与原 reference 一致。
- 当前百万首/中/末页三样本中位数分别为 **17.691 / 187.765 / 16.557 ms**。生产 SQL 没改，不把小幅波动称为新的优化收益。
- `uv lock --check`、Ruff、diff whitespace 通过；完整 pytest **1339 passed、47 skipped，416.27 s，无 warning**。
- Go race 编译和默认测试通过；带 race 的实际服务在 16 个并行客户端下完成 100 条真实流，内容、身份与时序均通过，无 DATA RACE。首次并发测试错误地数了空内容 role 的 `content` 键，已修正测试断言，原 SSE 和正式处理未改；该失败原因保留在验证报告。
- core/runtime/pipeline、原 Go 参考 handler、原验收函数 AST 均未改。Native SHA 一致；诊断前后 source SHA 一致；Git index 为空，HEAD 仍为 `e54d5354`。

## 复现和原始证据

单模式探针：

```bash
uv run python -m benchmarks.client_saturation \
  --scenario full --concurrency 1000 --chunks 64 \
  --warmup 5 --duration 20 --rate 20 --repetitions 5 \
  --correlate-requests --observation --workbench-refresh --json
```

去掉观察参数为 none；只保留 `--observation` 为 basic；使用 `--results-refresh` 为原 dashboard 请求轨迹。不能把不同组别的请求窗口混在一起减分位数。

`benchmarks/reports/` 中：

- `workbench-request-correlated-raw-2026-10-13.jsonl.gz`：全部 40 次原始诊断，含逐请求关联与来源信息。
- `workbench-request-correlated-driver-2026-10-13.py.gz`：四模式轮换的实际运行脚本。
- `workbench-request-correlated-analysis-2026-10-13.json.gz`：逐轮结果和原算法的诊断配对；其 summary 是逐列中位数，不作加法。
- `workbench-request-correlated-additive-summary-2026-10-13.json.gz`：同批尾请求加性平均表。
- `workbench-request-correlated-reader-2026-10-13.json.gz`、`workbench-request-correlated-middle-2026-10-13.json.gz`：同冻结数据复测。
- `workbench-request-correlated-pytest-2026-10-13.log.gz`、`workbench-request-correlated-race-2026-10-13.json.gz`、`workbench-request-correlated-integrity-2026-10-13.json.gz`：回归与一致性核对。

下一步若要归因到具体客户端 CPU/连接/内核机制，需要继续增加独立诊断证据；当前尚无 socket 首字节发送和内核收包时间。所有这些限制均不改变正式计时、精确 total、排序、七天明细及永久 summary 的含义。临时发压进程已退出，未 commit/push。
